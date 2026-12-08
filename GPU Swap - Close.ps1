# Cierra GPU Swap. Los programas siguen funcionando sin él (como si tuvieran turno).
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match "-m gpuswap" } | ForEach-Object {
	Stop-Process -Id $_.ProcessId -Force
}
