# Arranca GPU Swap sin ventana. Si ya estaba en marcha, no hace nada.
Set-Location $PSScriptRoot
$env:PYTHONUTF8 = '1'
$marcha = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ForEach-Object CommandLine
if ($marcha -match "-m gpuswap") { "GPU Swap ya estaba en marcha"; exit }
New-Item -ItemType Directory -Force data | Out-Null
$cmd = "cmd /c set PYTHONUTF8=1&& .venv\Scripts\python.exe -m gpuswap > data\gpuswap.log 2>&1"
$inicio = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }
$r = Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd; CurrentDirectory = $PSScriptRoot; ProcessStartupInformation = $inicio }
"GPU Swap: arrancado ($($r.ReturnValue))"
