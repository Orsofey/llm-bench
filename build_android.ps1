$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$android = Join-Path $root "android"

# Автоматически находим локальные JDK и Android SDK.
if (-not $env:JAVA_HOME -or -not (Test-Path -LiteralPath (Join-Path $env:JAVA_HOME "bin\java.exe"))) {
    $javaCandidates = @(
        (Join-Path ${env:ProgramFiles} "Android\Android Studio\jbr"),
        (Join-Path ${env:ProgramFiles} "Java\jdk-17")
    )
    $env:JAVA_HOME = $javaCandidates | Where-Object {
        Test-Path -LiteralPath (Join-Path $_ "bin\java.exe")
    } | Select-Object -First 1
}
if (-not $env:JAVA_HOME) {
    throw "JDK не найден. Установите Android Studio или JDK 17."
}
$env:Path = "$(Join-Path $env:JAVA_HOME 'bin');$env:Path"

if (-not $env:ANDROID_HOME -or -not (Test-Path -LiteralPath (Join-Path $env:ANDROID_HOME "platforms"))) {
    $sdkCandidates = @(
        $env:ANDROID_SDK_ROOT,
        (Join-Path $env:LOCALAPPDATA "Android\Sdk")
    )
    $env:ANDROID_HOME = $sdkCandidates | Where-Object {
        $_ -and (Test-Path -LiteralPath (Join-Path $_ "platforms"))
    } | Select-Object -First 1
}
if (-not $env:ANDROID_HOME) {
    throw "Android SDK не найден. Установите Android SDK через Android Studio."
}
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
Write-Host "JAVA_HOME=$env:JAVA_HOME"
Write-Host "ANDROID_HOME=$env:ANDROID_HOME"

$pythonExe = (& python -c "import sys; print(sys.executable)").Trim().Replace("\", "/")
if ($LASTEXITCODE -ne 0 -or -not $pythonExe) { throw "Python 3.12 не найден" }
Push-Location $android
try {
    & ".\gradlew.bat" "-PllmBenchPython=$pythonExe" assembleDebug
    if ($LASTEXITCODE -ne 0) { throw "Сборка APK завершилась ошибкой" }
} finally {
    Pop-Location
}
New-Item -ItemType Directory -Force (Join-Path $root "dist") | Out-Null
$apk = Join-Path $android "app\build\outputs\apk\debug\app-debug.apk"
if (-not (Test-Path -LiteralPath $apk)) { throw "Gradle не создал APK: $apk" }
Copy-Item -Force -LiteralPath $apk -Destination (Join-Path $root "dist\LLM-Bench-Android.apk")
Write-Host "`nГотово: $root\dist\LLM-Bench-Android.apk" -ForegroundColor Green
