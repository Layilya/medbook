#!/usr/bin/env bash
# Этап 4.3: показать ВСЕ сетевые правила системы.
# Сегмент = Docker-сеть. Контейнер может обмениваться пакетами только с участниками
# своих сетей; сети internal не имеют выхода наружу. Всё остальное запрещено.
#   bash scripts/show_rules.sh
set -u

echo "=== Сегменты сети и их участники ==="
for net in $(docker network ls --filter label=com.docker.compose.project=medbook --format '{{.Name}}' | sort); do
  internal=$(docker network inspect -f '{{.Internal}}' "$net")
  subnet=$(docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "$net")
  echo
  echo "■ $net   подсеть $subnet   internal(без выхода наружу)=$internal"
  docker network inspect -f '{{range .Containers}}{{.Name}}  {{.IPv4Address}}{{"\n"}}{{end}}' "$net" | sed '/^$/d' | sort | sed 's/^/    /'
done

echo
echo "=== Правила по контейнерам: в каких сегментах состоит (ALLOW внутри сегмента) ==="
for id in $(docker compose ps -q); do
  docker inspect -f '{{.Name}}: {{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$id"
done | sed 's#^/##' | sort | sed 's/^/    /'

echo
echo "=== Порты, опубликованные на хосте ==="
docker compose ps --format '    {{.Service}}: {{.Ports}}' | grep -E '0\.0\.0\.0|127\.0\.0\.1' || true

echo
echo "=== Политика по умолчанию ==="
echo "    DENY: контейнеры без общей сети не видят друг друга ни по имени, ни по IP;"
echo "    сети internal=true не имеют выхода в интернет; снаружи открыт только gateway:8080."
