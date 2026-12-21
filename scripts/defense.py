#!/usr/bin/env python3
"""Windows-compatible demonstrations, only on the local MedBook training stand."""
import argparse
import collections
import datetime as dt
import json
import os
import subprocess
import time
import urllib.parse
import uuid
from common import ROOT, BASE, compose, run, http, require, retry, admin_token, ids, containers, env_file

def status(method, path, body=None, token=None, **kw):
    code, data, headers = http(method,path,body,token,**kw)
    print(f"{method} {path.split('?')[0]} -> {code}")
    return code, data, headers

def rules():
    names = run("docker","network","ls","--filter","label=com.docker.compose.project=medbook-final","--format","{{.Name}}",capture=True).splitlines()
    for name in sorted(names):
        data = json.loads(run("docker","network","inspect",name,capture=True))[0]
        print(f"\n{name}: internal={data['Internal']}")
        for ipam in data["IPAM"]["Config"]:
            print("  subnet:",ipam.get("Subnet"))
        for c in data.get("Containers",{}).values():
            print("  ",c["Name"],c["IPv4Address"])
    compose("ps")
    print("ALLOW: peers on a common bridge. DENY: isolated bridge pairs. Published host ports listed above.")

PROBE = """import socket,sys
try:
    socket.create_connection((sys.argv[1],int(sys.argv[2])),timeout=2).close()
    print('OPEN')
except OSError:
    print('BLOCKED')
"""
def probe(source, target, port, expected):
    out = compose("exec","-T",source,"python","-c",PROBE,target,str(port),capture=True)
    require(out == expected, f"{source} -> {target}:{port}: {out} (expected {expected})")

def ip_of(service, network):
    cid = ids(service)[0]
    data = json.loads(run("docker","inspect",cid,capture=True))[0]
    return data["NetworkSettings"]["Networks"][network]["IPAddress"]

def network():
    for source,target,port in [
        ("appointment-service","postgres",5432),("appointment-service","redis",6379),
        ("appointment-service","rabbitmq1",5672),("appointment-service","catalog-service",8000),
        ("catalog-service","redis",6379),("notification-service","rabbitmq1",5672),
        ("auth-service","postgres",5432)]:
        probe(source,target,port,"OPEN")
    for source,target,port in [
        ("auth-service","redis",6379),("auth-service","rabbitmq1",5672),
        ("catalog-service","rabbitmq1",5672),("notification-service","redis",6379),
        ("auth-service",ip_of("redis","medbook-final_cache_net"),6379),
        ("catalog-service",ip_of("rabbitmq1","medbook-final_mq_net"),5672)]:
        probe(source,target,port,"BLOCKED")

def break_rule():
    net = "medbook-final_db_net"
    appts = ids("appointment-service")
    require(len(appts) == 2, "two appointment replicas")
    probe("appointment-service","postgres",5432,"OPEN")
    def uncached():
        day = dt.date.today() + dt.timedelta(days=100 + uuid.uuid4().int % 3000)
        return status("GET",f"/appointments/slots?doctor_id=1&date={day.isoformat()}")[0]
    require(uncached() == 200,"before network break HTTP 200")
    removed=[]
    try:
        for cid in appts:
            run("docker","network","disconnect",net,cid)
            removed.append(cid)
        probe("appointment-service","postgres",5432,"BLOCKED")
        require(uncached() >= 500,"legitimate DB path blocked, API 5xx")
    finally:
        for cid in removed:
            run("docker","network","connect",net,cid)
    retry(lambda:uncached()==200)
    print("Network restored, HTTP 200.")

def balance():
    counts = collections.Counter()
    for _ in range(20):
        code,_,heads = http("GET","/hello")
        require(code==200, "hello via WAF/Gateway/HAProxy")
        counts[heads.get("X-Backend-Server","unknown")] += 1
        time.sleep(0.04)
    print("HAProxy distribution:",dict(counts))
    require(len(counts)==2 and "unknown" not in counts,"two distinct HAProxy backends")

def replica_failure():
    cids=ids("catalog-service")
    require(len(cids)==2,"two catalog replicas")
    balance()
    try:
        run("docker","stop",cids[0])
        time.sleep(6)
        results=[http("GET","/hello") for _ in range(10)]
        require(all(r[0]==200 for r in results),"ten requests succeed on remaining replica")
        require(len({r[2].get("X-Backend-Server") for r in results})==1,"one backend remains")
        compose("--profile","tools","run","--rm","--no-deps","loadtest")
    finally:
        run("docker","start",cids[0])
    retry(lambda: len({http("GET","/hello")[2].get("X-Backend-Server") for _ in range(6)})==2)
    print("Replica restored.")

def rbac():
    admin=admin_token()
    email="rbac-"+uuid.uuid4().hex[:8]+"@example.com"
    password="Patient12345"
    code,user,_=status("POST","/auth/admin/users",{"email":email,"password":password,"full_name":"Тестовый пользователь","role":"patient"},admin)
    require(code==201,"admin created patient")
    code,data,_=status("POST","/auth/login",{"email":email,"password":password})
    require(code==200,"patient authenticated")
    patient=data["access_token"]
    require(status("GET","/auth/admin/users",token=patient)[0]==403,"patient denied admin operation")
    path=f"/auth/admin/users/{user['id']}/role"
    require(status("PATCH",path,{"role":"admin"},admin)[0]==200,"administrator granted role")
    require(status("GET","/auth/admin/users",token=patient)[0]==200,"existing token uses live role")
    require(status("PATCH",path,{"role":"patient"},admin)[0]==200,"administrator revoked role")
    require(status("GET","/auth/admin/users",token=patient)[0]==403,"role revocation effective immediately")
    require(status("GET","/auth/admin/users",headers={"X-User-Id":"1","X-User-Role":"admin"})[0]==401,"spoofed headers rejected")

def acl():
    for service,expected in [("acl-allowed","200"),("acl-denied","403")]:
        result = compose("--profile","tools","run","--rm","--no-deps",service,
             "--silent","--show-error","--cacert","/ca.crt","--connect-to","localhost:8443:waf:8443",
             "-o","/dev/null","-w","%{http_code}",BASE+"/acl-check", capture=True)
        require(result.endswith(expected),f"{service}: HTTP {result} (expected {expected})")
    result = compose("--profile","tools","run","--rm","--no-deps","acl-denied",
         "--silent","--show-error","--cacert","/ca.crt","--connect-to","localhost:8443:waf:8443",
         "-H","X-Forwarded-For: 172.29.231.10","-o","/dev/null","-w","%{http_code}",BASE+"/acl-check",capture=True)
    require(result.endswith("403"),"spoofed X-Forwarded-For cannot bypass ACL")

def tls():
    compose("--profile","tools","run","--rm","--no-deps","tls","verify")
    require(status("GET","/hello")[0]==200,"HTTPS verifies local CA, hostname and chain")

def rotate():
    compose("--profile","tools","run","--rm","--no-deps","tls","rotate")
    compose("exec","-T","waf","nginx","-s","reload")
    tls()

def waf():
    # CRS demonstration with harmless test vectors on this localhost endpoint.
    for label,q in [("normal","doctor"),("SQLi","1 OR 1=1 UNION SELECT NULL"),("XSS","<script>alert(1)</script>")]:
        path="/hello?q="+urllib.parse.quote(q)
        require(status("GET",path)[0]==(200 if label=="normal" else 403),label+" rule")
    # Reset in-memory rolling counters for reproducible result. Strict global mode:
    # ALL requests, not only /waf-check, are capped at 10 per 60 seconds.
    env=dict(os.environ,WAF_REQUESTS_PER_MINUTE="10")
    try:
        compose("up","-d","--no-deps","--force-recreate","--wait","rate-guard",env=env)
        time.sleep(7)  # WAF Docker DNS cache ttl=5s
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=11) as pool:
            codes = list(pool.map(
                lambda _: status("GET", "/hello")[0],
                range(11)
            ))

        require(
            codes.count(200) == 10 and codes.count(429) == 1,
            f"strict global WAF: {codes}"
        )

    finally:
        normal=dict(os.environ,WAF_REQUESTS_PER_MINUTE=env_file().get("WAF_REQUESTS_PER_MINUTE","1200"))
        compose("up","-d","--no-deps","--force-recreate","--wait","rate-guard",env=normal)
        time.sleep(7)
    print("Normal UI rate limit restored (10/min on /auth/login and /waf-check).")
    compose("logs","--tail","20","waf","rate-guard")

def backup():
    compose("exec","-T","backup","sh","/scripts/backup.sh","--once")
    compose("exec","-T","backup","sh","-c",'sh /scripts/restore.sh "$(ls -1 /backups | grep -E "^[0-9].*Z$" | sort | tail -n1)" appointment_db --check')
    print("Backup restored into a separate temporary database (main data unchanged).")

def psql(service,*args,capture=True):
    return compose("exec","-T",service,"psql","-U","postgres","-v","ON_ERROR_STOP=1",*args,capture=capture)

def db_failover():
    # Destructive topology test requires explicit confirmation, run last.
    print(psql("postgres","-d","postgres","-c","SELECT application_name,state,sync_state,replay_lag FROM pg_stat_replication"))
    require(psql("postgres-replica","-d","postgres","-tAc","SELECT pg_is_in_recovery()")=="t","standby before failure")
    admin=admin_token()
    def write():
        return http("POST","/auth/admin/users",{"email":"failover-"+uuid.uuid4().hex[:10]+"@example.com","password":"Training12345","full_name":"Failover test","role":"patient"},admin)
    require(write()[0]==201,"write to primary before failure")
    cid=ids("postgres")[0]
    run("docker","update","--restart=no",cid)
    run("docker","kill",cid)
    start=time.monotonic()
    require(run("docker","inspect","-f","{{.State.Running}}",cid,capture=True)=="false","old primary fenced")
    print(psql("postgres-replica","-d","postgres","-c","SELECT pg_promote(true,30)",capture=True))
    require(psql("postgres-replica","-d","postgres","-tAc","SELECT pg_is_in_recovery()")=="f","standby promoted")
    def successful_write():
        nonlocal admin
        try:
            code,_,_=write()
            print("API write after promotion:",code)
            if code==401:
                admin=admin_token()
            return code==201
        except OSError:
            return False
    retry(successful_write,120)
    print(f"Measured RTO: {time.monotonic()-start:.1f} seconds. Old primary is STOPPED. Do not start it.")
    print("To reset the demo with fresh data, use the explicit cleanup instructions in README.")

def rmq(node,*args):
    return compose("exec","-T","-u","rabbitmq",node,"rabbitmqctl","-q",*args,capture=True)

def broker_failover():
    queue="notification.appointments"
    print(rmq("rabbitmq1","cluster_status"))
    def leader(node):
        rows=rmq(node,"list_queues","name","type","leader","members","messages").splitlines()
        for row in rows:
            cols=row.split()
            if cols and cols[0]==queue:
                print(row)
                return cols[2].split("@")[-1]
        raise RuntimeError("queue not found")
    old=leader("rabbitmq1")
    require(old in {"rabbitmq1","rabbitmq2","rabbitmq3"},"queue leader found")
    survivor=next(n for n in ("rabbitmq1","rabbitmq2","rabbitmq3") if n!=old)
    cid=ids(old)[0]
    try:
        run("docker","update","--restart=no",cid)
        run("docker","kill",cid)
        new=retry(lambda: (n if (n:=leader(survivor))!=old else None),90)
        require(new!=old,"new quorum leader: "+new)
        # Entire booking workflow also verifies async notification via the surviving quorum.
        run(os.sys.executable,"scripts/demo.py")
    finally:
        run("docker","update","--restart=unless-stopped",cid)
        run("docker","start",cid)

def monitoring():
    code,data,_=http("GET","/api/v1/targets",base="http://localhost:19090")
    require(code==200,"Prometheus reachable")
    targets=data["data"]["activeTargets"]
    for t in targets:
        print(t["labels"]["job"],t["scrapeUrl"],t["health"],t.get("lastError",""))
    required={"medbook-services","node","postgres","redis","rabbitmq","nginx","haproxy","alertmanager","endpoint-checks"}
    up={t["labels"]["job"] for t in targets if t["health"]=="up"}
    require(required<=up,f"required jobs available, missing {required-up}")
    require(all(t["health"]=="up" for t in targets if t["labels"]["job"] in required),"all required targets UP")

def kibana():
    for name,pattern in [("medbook-logs","medbook-logs-*"),("medbook-alerts","medbook-alerts-*")]:
        code, data, _=http("POST","/api/data_views/data_view",{"data_view":{"title":pattern,"name":name,"id":name,"timeFieldName":"@timestamp"},"override":True},headers={"kbn-xsrf":"medbook"},base="http://localhost:5601")
        print(name,code)
        if code not in (200,201,409): print(data)
        require(code in (200,201,409),"Kibana data view "+pattern)

def security():
    # Trigger warning and HTTP failure, then verify actual webhook delivery in receiver.
    started=dt.datetime.now(dt.timezone.utc)
    code,_,_=status("POST","/auth/login",{"email":"invalid-"+uuid.uuid4().hex[:8]+"@example.com","password":"WrongPassword123"})
    require(code==401,"invalid login generated warning event")
    cids=ids("catalog-service")
    try:
        for cid in cids: run("docker","stop",cid)
        time.sleep(6)
        require(status("GET","/hello")[0]>=500,"catalog outage generated critical event")
    finally:
        for cid in cids: run("docker","start",cid)
    def events():
        code,data,_=http("GET","/alerts",base="http://localhost:18080")
        kinds={e["event"].get("alert_rule") for e in data if isinstance(e["event"],dict) and dt.datetime.fromisoformat(e["received_at"]) >= started}
        return data if {"FailedLogin","ServiceHTTPFailure"}<=kinds else None
    records=retry(events,180)
    for record in records:
        if record["event"].get("alert_rule") in ("FailedLogin","ServiceHTTPFailure"):
            print(json.dumps(record,ensure_ascii=False))
    print("Open Kibana Discover and the webhook endpoint /alerts.")

def main():
    parser=argparse.ArgumentParser()
    funcs={"rules":rules,"network":network,"break-rule":break_rule,"balance":balance,"replica-failure":replica_failure,
        "rbac":rbac,"acl":acl,"tls":tls,"rotate-tls":rotate,"waf":waf,"backup":backup,
        "db-failover":db_failover,"broker-failover":broker_failover,"monitoring":monitoring,"kibana":kibana,"security":security}
    parser.add_argument("scenario", choices=funcs)
    parser.add_argument("--confirm",action="store_true",help="Allow permanent DB topology change")
    args=parser.parse_args()
    if args.scenario=="db-failover" and not args.confirm:
        parser.error("DB failover permanently promotes the standby; run last, with --confirm")
    funcs[args.scenario]()

if __name__=="__main__":
    main()
