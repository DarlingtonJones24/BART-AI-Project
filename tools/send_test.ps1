# Send a test order message to BART one or more times.
#
# Usage (from the LabelIntegration folder, in a second PowerShell window):
#   .\tools\send_test.ps1 -Product karbonade
#   .\tools\send_test.ps1 -Product boomstammetjes -Count 20
#   .\tools\send_test.ps1 -Product karbonade -Count 20 -DelaySeconds 8
#
# Keep the matching pack still under the camera during the whole run.
# If PowerShell blocks the script, run once:
#   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

param(
    [ValidateSet("boomstammetjes", "karbonade")]
    [string]$Product = "karbonade",
    [int]$Count = 1,
    [int]$DelaySeconds = 8,
    [string]$TargetHost = "127.0.0.1",
    [int]$Port = 7000
)

$messages = @{
    "boomstammetjes" = '<?xml version="1.0" encoding="utf-8"?><data Batch_Number="" Plu_Name="BOOMSTAMMETJES HAM EN KAAS" Plu_Number="VERIFY_PLU" Quick_Send_Event="8" Weight="0,400" Pack_Price="3,99" Best_Before_Date="23-07-25" Labeller1="45573"/>'
    "karbonade"      = '<?xml version="1.0" encoding="utf-8"?><data Batch_Number="" Plu_Name="RIB KARBONADE" Plu_Number="VERIFY_PLU" Quick_Send_Event="8" Weight="0,330" Unit_Price="8,63" Pack_Price="2,85" Best_Before_Date="24-07-25" Labeller1="45573"/>'
}

$bytes = [System.Text.Encoding]::UTF8.GetBytes($messages[$Product])

$check = Test-NetConnection $TargetHost -Port $Port -WarningAction SilentlyContinue
if (-not $check.TcpTestSucceeded) {
    Write-Host "BART is not listening on ${TargetHost}:${Port}. Start BART first and wait for 'Listening for BART XML'." -ForegroundColor Red
    exit 1
}

for ($i = 1; $i -le $Count; $i++) {
    try {
        $client = [System.Net.Sockets.TcpClient]::new($TargetHost, $Port)
        $stream = $client.GetStream()
        $stream.Write($bytes, 0, $bytes.Length)
        $client.Client.Shutdown([System.Net.Sockets.SocketShutdown]::Send)
        $client.Close()
        Write-Host "Sent $Product message $i of $Count"
    } catch {
        Write-Host "Send $i failed: $($_.Exception.Message)" -ForegroundColor Red
    }
    if ($i -lt $Count) { Start-Sleep -Seconds $DelaySeconds }
}
Write-Host "Done. Now run: .\run.cmd tools\summarize_results.py"
