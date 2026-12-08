# Pausa o reanuda GPU Swap (para un comando de K-Desktop o un atajo). Con -Minutos N, pausa N minutos.
param([int]$Minutos = 0)
$url = "http://127.0.0.1:8095"
try {
    $estado = Invoke-RestMethod "$url/estado" -TimeoutSec 3
} catch {
    exit 1  # GPU Swap no está en marcha
}
if ($estado.bloqueo -eq "pausa" -and $Minutos -eq 0) {
    Invoke-RestMethod "$url/pausa" -Method Delete -TimeoutSec 3 | Out-Null
} else {
    $cuerpo = if ($Minutos -gt 0) { "{`"minutos`": $Minutos}" } else { "{}" }
    Invoke-RestMethod "$url/pausa" -Method Post -Body $cuerpo -ContentType "application/json" -TimeoutSec 3 | Out-Null
}
