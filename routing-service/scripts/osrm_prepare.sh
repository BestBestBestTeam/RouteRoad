#!/usr/bin/env bash
# Подготовка данных OSRM по Новосибирску: выгрузка OSM, вырезка рамки,
# сборка графа. Шаг 1 задачи «время и расстояния через OSRM».
#
# Что происходит (каждый шаг пропускается, если его файл уже есть —
# повторный запуск ничего не качает и не пересобирает):
#   1) выгрузка OpenStreetMap: Geofabrik «Сибирский федеральный округ»
#      (готовой городской выгрузки Новосибирска нет ни у BBBike, ни у
#      Geofabrik — см. README, раздел «Матрицы времени через OSRM»);
#   2) osmium вырезает рамку по Новосибирску (--bbox) со стратегией
#      complete_ways, чтобы way не рвался на границе рамки;
#   3) osrm-extract (профиль car) -> osrm-partition -> osrm-customize.
#
# Результат — osrm-data/novosibirsk.osrm.* в КОРНЕ репозитория (папка в
# .gitignore). Их читает сервис osrm из compose.yaml:
#   docker compose --profile osrm up -d osrm
#
# На компьютер ничего не ставится: osmium и osrm-* работают контейнерами
# Docker (образ osrm/osrm-backend и маленький образ с osmium-tool из Debian).
#
# Запуск:
#   scripts/osrm_prepare.sh              # обычный запуск (спросит про качание)
#   scripts/osrm_prepare.sh --yes        # без вопроса
#   scripts/osrm_prepare.sh --force      # пересобрать рамку и граф
#   scripts/osrm_prepare.sh --refresh    # перескачать выгрузку Geofabrik
#
# Переменные окружения: OSRM_DATA_DIR, OSRM_PBF_URL, OSRM_BBOX, OSRM_IMAGE,
# OSMIUM_IMAGE, OSMIUM_BASE_IMAGE.
#
# Данные: участники OpenStreetMap, openstreetmap.org/copyright (ODbL).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATA_DIR="${OSRM_DATA_DIR:-$REPO_ROOT/osrm-data}"

# Источник выгрузки. Рамка ниже — только Новосибирск, остальное отбрасывается.
GEOFABRIK_URL="${OSRM_PBF_URL:-https://download.geofabrik.de/russia/siberian-fed-district/siberian-fed-district-latest.osm.pbf}"
SRC_NAME="${GEOFABRIK_URL##*/}"
SRC_PBF="$DATA_DIR/$SRC_NAME"
CLIPPED_NAME="novosibirsk.osm.pbf"
CLIPPED_PBF="$DATA_DIR/$CLIPPED_NAME"
GRAPH="$DATA_DIR/novosibirsk.osrm"

# Рамка вырезки. Генератор даёт точки в радиусе 12 км от 55.030, 82.920
# (app/generator/scenario.py: CENTER_LAT/CENTER_LON, RADIUS_KM). Берём 17 км
# (радиус + запас 5 км) и округляем рамку наружу: запас нужен и на то, чтобы
# OSRM привязывал крайние точки к дорогам внутри рамки, а не к пустоте.
# Формат osmium: lon_min,lat_min,lon_max,lat_max.
BBOX="${OSRM_BBOX:-82.62,54.87,83.22,55.19}"

# Образы закреплены по дайджесту: граф OSRM, собранный одной версией, другая
# может не прочитать. osrm-backend@sha256:af5d4a83… — это v5.26.0 (на Hub тега
# нет, новейший версионный тег — v5.25.0, а latest указывает на v5.26.0).
OSRM_IMAGE="${OSRM_IMAGE:-osrm/osrm-backend@sha256:af5d4a83fb90086a43b1ae2ca22872e6768766ad5fcbb07a29ff90ec644ee409}"
OSRM_PROFILE="/opt/car.lua"          # профиль car внутри образа osrm
OSMIUM_IMAGE="${OSMIUM_IMAGE:-routeroad-osmium}"
# Даты в теге debian неизменны: bookworm-20261123-slim = то, что лежало в
# bookworm-slim на момент подготовки (дайджест sha256:e67eeead736f…).
OSMIUM_BASE_IMAGE="${OSMIUM_BASE_IMAGE:-debian:bookworm-20261123-slim}"

usage() {
  sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
}

FORCE=0
REFRESH=0
ASSUME_YES=0
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    --refresh) REFRESH=1 ;;
    -y | --yes) ASSUME_YES=1 ;;
    -h | --help) usage; exit 0 ;;
    *) echo "неизвестный аргумент: $arg" >&2; usage; exit 2 ;;
  esac
done

size_mib() { awk -v b="${1:-0}" 'BEGIN{printf "%.1f MiB", b/1048576}'; }
file_bytes() { wc -c < "$1" | tr -d '[:space:]'; }

# Замер времени каждого этапа: по нему видно, что именно тормозит подготовку.
STAGE=$SECONDS
TIMINGS=()
mark_stage() {
  TIMINGS+=("$1: $((SECONDS - STAGE)) с")
  STAGE=$SECONDS
}

docker info >/dev/null 2>&1 || {
  echo "Docker не доступен: запусти Docker Desktop (или docker service)." >&2
  exit 1
}

mkdir -p "$DATA_DIR"

# Bind mount: в Git Bash путь надо передавать в Windows-виде, а конвертацию
# путей MSYS отключить, иначе /data внутри контейнера превратится в C:/...
case "$(uname -s)" in
  MINGW* | MSYS* | CYGWIN*) MOUNT_SOURCE="$(cd "$DATA_DIR" && pwd -W)" ;;
  *) MOUNT_SOURCE="$DATA_DIR" ;;
esac
# На Linux контейнер пишет от root — файлы в репозитории было бы нельзя
# удалить без sudo; пускаем контейнеры от текущего пользователя.
USER_ARGS=()
if [ "$(uname -s)" = "Linux" ]; then
  USER_ARGS=(--user "$(id -u):$(id -g)")
fi
docker_run() { env MSYS_NO_PATHCONV=1 docker run --rm "${USER_ARGS[@]}" "$@"; }

START=$SECONDS
echo "каталог данных: $DATA_DIR"
echo "рамка (lon_min,lat_min,lon_max,lat_max): $BBOX"

if [ "$FORCE" -eq 1 ]; then
  echo "--force: удаляем вырезанную рамку и собранный граф"
  rm -f "$CLIPPED_PBF" "$GRAPH".*
fi

# --- 1. Выгрузка OSM -------------------------------------------------------
if [ -f "$SRC_PBF" ] && [ "$REFRESH" -eq 0 ]; then
  echo "1/3 выгрузка уже скачана ($(size_mib "$(file_bytes "$SRC_PBF")")): $SRC_NAME"
else
  echo "1/3 источник: $GEOFABRIK_URL"
  BYTES="$(curl -sIL "$GEOFABRIK_URL" \
    | awk 'BEGIN{IGNORECASE=1} /^content-length:/{v=$2} END{print v+0}')"
  echo "    размер файла: $(size_mib "$BYTES")"
  if [ "$ASSUME_YES" -eq 0 ]; then
    printf "    скачать %s? [y/N] " "$(size_mib "$BYTES")"
    read -r answer
    case "$answer" in
      [yY] | [yY][eE][sS]) ;;
      *) echo "    отменено по ответу пользователя"; exit 1 ;;
    esac
  fi
  # Качаем в .part и только потом переименовываем: оборванная загрузка не
  # будет принята за готовый файл при следующем запуске.
  curl -L --fail --progress-bar -o "$SRC_PBF.part" "$GEOFABRIK_URL"
  mv "$SRC_PBF.part" "$SRC_PBF"
  echo "    скачано: $(size_mib "$(file_bytes "$SRC_PBF")")"
fi
mark_stage "выгрузка OSM"

# --- 2. Вырезка рамки (osmium) --------------------------------------------
# Образа osmium в официальных репозиториях нет, поэтому собираем маленький
# локальный образ с osmium-tool из Debian (кэш Docker делает это один раз).
if ! docker image inspect "$OSMIUM_IMAGE" >/dev/null 2>&1; then
  echo "2/3 собираем образ с osmium-tool: $OSMIUM_IMAGE (из $OSMIUM_BASE_IMAGE)"
  docker build -t "$OSMIUM_IMAGE" - <<DOCKERFILE
FROM $OSMIUM_BASE_IMAGE
RUN apt-get update \\
    && apt-get install -y --no-install-recommends osmium-tool \\
    && rm -rf /var/lib/apt/lists/*
DOCKERFILE
fi

if [ -f "$CLIPPED_PBF" ]; then
  echo "2/3 рамка уже вырезана ($(size_mib "$(file_bytes "$CLIPPED_PBF")")): $CLIPPED_NAME"
else
  echo "2/3 вырезаем рамку $BBOX -> $CLIPPED_NAME"
  docker_run -v "$MOUNT_SOURCE:/data" "$OSMIUM_IMAGE" \
    osmium extract --bbox="$BBOX" --strategy=complete_ways \
    -o "/data/$CLIPPED_NAME" "/data/$SRC_NAME"
  echo "    готово: $(size_mib "$(file_bytes "$CLIPPED_PBF")")"
fi
mark_stage "вырезка рамки (osmium)"

# --- 3. Граф OSRM (extract -> partition -> customize) ---------------------
# Маркер собранного графа — .mldgr: его создаёт osrm-customize для алгоритма
# mld, и именно его читает osrm-routed --algorithm mld. (Файла .osrm.metadata
# в osrm-backend v5.26.0 нет — проверено, — поэтому по нему сборку не
# узнать.)
if [ -f "$GRAPH.mldgr" ]; then
  echo "3/3 граф уже собран:"
  ls -1 "$GRAPH".* | while read -r f; do
    echo "    $(basename "$f") $(size_mib "$(file_bytes "$f")")"
  done
else
  echo "3/3 osrm-extract (профиль car, это самый долгий шаг)"
  # --entrypoint указываем явно: в образе точка входа — osrm-routed.
  docker_run --entrypoint osrm-extract -w /data -v "$MOUNT_SOURCE:/data" \
    "$OSRM_IMAGE" -p "$OSRM_PROFILE" "/data/$CLIPPED_NAME"
  echo "    osrm-partition"
  docker_run --entrypoint osrm-partition -w /data -v "$MOUNT_SOURCE:/data" \
    "$OSRM_IMAGE" "/data/novosibirsk.osrm"
  echo "    osrm-customize"
  docker_run --entrypoint osrm-customize -w /data -v "$MOUNT_SOURCE:/data" \
    "$OSRM_IMAGE" "/data/novosibirsk.osrm"
fi
mark_stage "сборка графа (osrm-*)"

echo
echo "время по этапам:"
for timing in "${TIMINGS[@]}"; do
  echo "    $timing"
done
echo "итого за $((SECONDS - START)) с, файлы в $DATA_DIR:"
du -h "$DATA_DIR" | sort -k2
echo
echo "запуск сервера: docker compose --profile osrm up -d osrm"
# /status в osrm-backend v5.26.0 отвечает 400 (эндпоинта нет), поэтому
# проверяем /table — он же нужен расчётчику.
echo "проверка:       curl -s \"http://127.0.0.1:\${OSRM_PORT:-5000}/table/v1/driving/82.920,55.030;82.979,55.033?annotations=duration,distance\""
