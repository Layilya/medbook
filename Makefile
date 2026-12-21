.PHONY: setup up up-mon up-full down ps demo rules netcheck break backup failover broker-failover waf rbac tls load
setup:
	python3 scripts/setup.py
up:
	docker compose up -d --build
up-mon:
	docker compose --profile monitoring up -d --build
up-full:
	docker compose --profile monitoring --profile security up -d --build
down:
	docker compose --profile monitoring --profile security --profile host-metrics down
ps:
	docker compose ps
demo:
	python3 scripts/demo.py
rules:
	python3 scripts/defense.py rules
netcheck:
	python3 scripts/defense.py network
break:
	python3 scripts/defense.py break-rule
backup:
	python3 scripts/defense.py backup
failover:
	python3 scripts/defense.py db-failover --confirm
broker-failover:
	python3 scripts/defense.py broker-failover
waf:
	python3 scripts/defense.py waf
rbac:
	python3 scripts/defense.py rbac
tls:
	python3 scripts/defense.py tls
load:
	docker compose --profile tools run --rm --no-deps loadtest
