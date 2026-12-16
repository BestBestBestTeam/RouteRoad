<#
Сборка данных OSRM по Новосибирску: выгрузка OSM, вырезка рамки, сборка графа.
Шаг 1 задачи «время и расстояния через OSRM». Аналог osrm_prepare.sh.

Шаги (каждый пропускается, если его файл уже есть — повторный запуск ничего
не качает и не пересобирает):
  1) выгрузка OpenStreetMap: Geofabrik «Сибирский федеральный округ»;
  2) osmium вырезает рамку по Новосибирску (-bbox, стратегия complete_ways);
  3) osrm-extract (профиль car) -> osrm-partition -> osrm-customize.

Результат — osrm-data/novosibirsk.osrm.* в КОРНЕ репозитория (папка в
.gitignore). Читает их сервис osrm из compose.yaml:
  docker compose --profile osrm up -d osrm

Запуск (из корня репозитория):
  powershell -ExecutionPolicy Bypass -File routing-service\scripts\osrm_prepare.ps1
  ... -Force      пересобрать рамку и граф
  ... -Refresh    перескачать выгрузку Geofabrik
  ... -Yes        не спрашивать разрешение на скачивание

Переменные окружения: OSRM_DATA_DIR, OSRM_PBF_URL, OSRM_BBOX, OSRM_IMAGE,
OSMIUM_IMAGE, OSMIUM_BASE_IMAGE.

Данные: участники OpenStreetMap, openstreetmap.org/copyright (ODbL).
#>
[CmdletBinding()]
param(
    [switch]$Force,
    [switch]$Refresh,
    [switch]$Yes
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$DataDir = if ($env:OSRM_DATA_DIR) { $env:OSRM_DATA_DIR } else { Join-Path $RepoRoot 'osrm-data' }
$SourceUrl = if ($env:OSRM_PBF_URL) { $env:OSRM_PBF_URL } else { 'https://download.geofabrik.de/russia/siberian-fed-district/siberian-fed-district-latest.osm.pbf' }
$SourceName = $SourceUrl.TrimEnd('/').Split('/')[-1]
$SourcePbf = Join-Path $DataDir $SourceName
$ClippedName = 'novosibirsk.osm.pbf'
$ClippedPbf = Join-Path $DataDir $ClippedName
$Graph = Join-Path $DataDir 'novosibirsk.osrm'

# Рамка: генератор даёт точки в радиусе 12 км от 55.030, 82.920
# (app/generator/scenario.py), берём 17 км (радиус + запас 5 км) и округляем
# наружу — запас нужен и на привязку OSRM к дорогам у края рамки.
# Формат osmium: lon_min,lat_min,lon_max,lat_max.
$Bbox = if ($env:OSRM_BBOX) { $env:OSRM_BBOX } else { '82.62,54.87,83.22,55.19' }

# Образ закреплён по дайджесту: osrm/osrm-backend@sha256:af5d4a83… — это
# v5.26.0 (на Hub тега v5.26.0 нет, новейший версионный тег — v5.25.0, а
# latest указывает на v5.26.0). Граф OSRM привязан к версии программы.
$OsrmImage = if ($env:OSRM_IMAGE) { $env:OSRM_IMAGE } else { 'osrm/osrm-backend@sha256:af5d4a83fb90086a43b1ae2ca22872e6768766ad5fcbb07a29ff90ec644ee409' }
$OsrmProfile = '/opt/car.lua'      # профиль car внутри образа osrm
$OsmiumImage = if ($env:OSMIUM_IMAGE) { $env:OSMIUM_IMAGE } else { 'routeroad-osmium' }
# Даты в теге debian неизменны: bookworm-20261123-slim — то, что лежало в
# bookworm-slim на момент подготовки (дайджест sha256:e67eeead736f…).
$OsmiumBaseImage = if ($env:OSMIUM_BASE_IMAGE) { $env:OSMIUM_BASE_IMAGE } else { 'debian:bookworm-20261123-slim' }

function Format-Mib([long]$Bytes) {
    return ('{0:N1} MiB' -f ($Bytes / 1MB))
}

function Get-FileSize([string]$Path) {
    if (Test-Path -LiteralPath $Path) { return (Get-Item -LiteralPath $Path).Length }
    return 0
}

# Замер времени каждого этапа: по нему видно, что именно тормозит подготовку.
$StageSw = [System.Diagnostics.Stopwatch]::StartNew()
$Timings = [ordered]@{}
function Mark-Stage([string]$Name) {
    $script:Timings[$Name] = [math]::Round($script:StageSw.Elapsed.TotalSeconds, 1)
    $script:StageSw.Restart()
}

# Проверка наличия образа: у docker image inspect сообщение об ошибке в
# stderr, а в Windows PowerShell 5.1 перенаправление stderr вместе с
# $ErrorActionPreference='Stop' превращает его в фатальную ошибку. Поэтому
# перенаправление делаем при пониженном ErrorActionPreference.
function Test-DockerImage([string]$Name) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'SilentlyContinue'
    & docker image inspect $Name | Out-Null
    $ok = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $previous
    return $ok
}

function Invoke-Docker([string[]]$DockerArgs) {
    Write-Verbose "docker $($DockerArgs -join ' ')"
    & docker @DockerArgs
    if ($LASTEXITCODE -ne 0) {
        throw "docker завершился с кодом $LASTEXITCODE"
    }
}

# Путь для bind mount: Docker Desktop хочет прямые слеши.
$Mount = (($DataDir -replace '\\', '/') + ':/data')
$UserArgs = @()
if ($PSVersionTable.PSVersion.Major -ge 6 -and $IsLinux) {
    # Иначе контейнер пишет файлы от root, и их не удалить без sudo.
    $id = & id -u
    $gid = & id -g
    $UserArgs = @('--user', "$id`:$gid")
}

try {
    & docker version --format '{{.Server.Version}}' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw '' }
}
catch {
    throw 'Docker не доступен: запусти Docker Desktop.'
}

if (-not (Test-Path -LiteralPath $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir | Out-Null
}

$Stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
Write-Host "каталог данных: $DataDir"
Write-Host "рамка (lon_min,lat_min,lon_max,lat_max): $Bbox"

if ($Force) {
    Write-Host '--Force: удаляем вырезанную рамку и собранный граф'
    if (Test-Path -LiteralPath $ClippedPbf) { Remove-Item -LiteralPath $ClippedPbf }
    Get-ChildItem -LiteralPath $DataDir -Filter 'novosibirsk.osrm*' |
        Remove-Item -Force
}

# --- 1. Выгрузка OSM -------------------------------------------------------
if ((Get-FileSize $SourcePbf) -gt 0 -and -not $Refresh) {
    Write-Host ("1/3 выгрузка уже скачана ({0}): {1}" -f (Format-Mib (Get-FileSize $SourcePbf)), $SourceName)
}
else {
    Write-Host "1/3 источник: $SourceUrl"
    # Размер узнаём до скачивания — файл может быть в сотни МБ.
    $Head = Invoke-WebRequest -Uri $SourceUrl -Method Head -UseBasicParsing
    $Size = [long]($Head.Headers['Content-Length'] | Select-Object -First 1)
    Write-Host ("    размер файла: {0}" -f (Format-Mib $Size))
    if (-not $Yes) {
        $answer = Read-Host ("    скачать {0}? [y/N]" -f (Format-Mib $Size))
        if ($answer -notmatch '^(y|yes)$') {
            Write-Host '    отменено по ответу пользователя'
            return
        }
    }
    # Качаем в .part: оборванную загрузку не примем за готовый файл.
    $PartFile = "$SourcePbf.part"
    & curl.exe -L --fail --progress-bar -o $PartFile $SourceUrl
    if ($LASTEXITCODE -ne 0) { throw "curl.exe завершился с кодом $LASTEXITCODE" }
    Move-Item -Force -Path $PartFile -Destination $SourcePbf
    Write-Host ("    скачано: {0}" -f (Format-Mib (Get-FileSize $SourcePbf)))
}

Mark-Stage 'выгрузка OSM'

# --- 2. Вырезка рамки (osmium) --------------------------------------------
# Официального образа osmium нет, поэтому собираем маленький локальный образ
# с osmium-tool из Debian (дальше работает кэш Docker).
if (-not (Test-DockerImage $OsmiumImage)) {
    Write-Host "2/3 собираем образ с osmium-tool: $OsmiumImage (из $OsmiumBaseImage)"
    # Контекст сборки — внутри osrm-data (она в .gitignore), после сборки
    # удаляем: за репозиторий скрипт ничего не пишет.
    $BuildContext = Join-Path $DataDir 'osmium-dockerfile'
    New-Item -ItemType Directory -Force -Path $BuildContext | Out-Null
    @(
        "FROM $OsmiumBaseImage",
        'RUN apt-get update \'
        '    && apt-get install -y --no-install-recommends osmium-tool \'
        '    && rm -rf /var/lib/apt/lists/*'
    ) | Set-Content -Encoding ascii -Path (Join-Path $BuildContext 'Dockerfile')
    Invoke-Docker @('build', '-t', $OsmiumImage, $BuildContext)
    Remove-Item -Recurse -Force -LiteralPath $BuildContext
}

if ((Get-FileSize $ClippedPbf) -gt 0) {
    Write-Host ("2/3 рамка уже вырезана ({0}): {1}" -f (Format-Mib (Get-FileSize $ClippedPbf)), $ClippedName)
}
else {
    Write-Host "2/3 вырезаем рамку $Bbox -> $ClippedName"
    Invoke-Docker (@('run', '--rm') + $UserArgs + @(
        '-v', $Mount, $OsmiumImage,
        'osmium', 'extract', "--bbox=$Bbox", '--strategy=complete_ways',
        '-o', "/data/$ClippedName", "/data/$SourceName"))
    Write-Host ("    готово: {0}" -f (Format-Mib (Get-FileSize $ClippedPbf)))
}
Mark-Stage 'вырезка рамки (osmium)'

# --- 3. Граф OSRM (extract -> partition -> customize) ---------------------
# Маркер собранного графа — .mldgr: его создаёт osrm-customize для алгоритма
# mld, и именно его читает osrm-routed --algorithm mld. (Файла .osrm.metadata
# в osrm-backend v5.26.0 нет — проверено, — поэтому по нему сборку не узнать.)
if (Test-Path -LiteralPath "$Graph.mldgr") {
    Write-Host '3/3 граф уже собран:'
    Get-ChildItem -LiteralPath $DataDir -Filter 'novosibirsk.osrm*' | ForEach-Object {
        Write-Host ("    {0} {1}" -f $_.Name, (Format-Mib $_.Length))
    }
}
else {
    # --entrypoint указываем явно: точка входа образа — osrm-routed.
    Write-Host '3/3 osrm-extract (профиль car, самый долгий шаг)'
    Invoke-Docker (@('run', '--rm', '--entrypoint', 'osrm-extract', '-w', '/data', '-v', $Mount, $OsrmImage,
        '-p', $OsrmProfile, "/data/$ClippedName"))
    Write-Host '    osrm-partition'
    Invoke-Docker (@('run', '--rm', '--entrypoint', 'osrm-partition', '-w', '/data', '-v', $Mount, $OsrmImage,
        '/data/novosibirsk.osrm'))
    Write-Host '    osrm-customize'
    Invoke-Docker (@('run', '--rm', '--entrypoint', 'osrm-customize', '-w', '/data', '-v', $Mount, $OsrmImage,
        '/data/novosibirsk.osrm'))
}
Mark-Stage 'сборка графа (osrm-*)'

$Stopwatch.Stop()
Write-Host ''
Write-Host 'время по этапам:'
$Timings.GetEnumerator() | ForEach-Object {
    Write-Host ('    {0}: {1} с' -f $_.Key, $_.Value)
}
Write-Host ('итого за {0:N0} с, файлы в {1}:' -f $Stopwatch.Elapsed.TotalSeconds, $DataDir)
Get-ChildItem -LiteralPath $DataDir | ForEach-Object {
    Write-Host ("    {0,-34} {1}" -f $_.Name, (Format-Mib $_.Length))
}
$Total = (Get-ChildItem -LiteralPath $DataDir | Measure-Object -Property Length -Sum).Sum
Write-Host ("    всего: {0}" -f (Format-Mib $Total))
Write-Host ''
Write-Host 'запуск сервера: docker compose --profile osrm up -d osrm'
# /status в osrm-backend v5.26.0 отвечает 400 (эндпоинта нет), поэтому
# проверяем /table — он же нужен расчётчику.
Write-Host 'проверка:       curl.exe -s "http://127.0.0.1:5000/table/v1/driving/82.920,55.030;82.979,55.033?annotations=duration,distance"'
