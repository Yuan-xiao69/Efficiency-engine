[Windows.Devices.Geolocation.Geolocator, Windows.Devices.Geolocation, ContentType = WindowsRuntime] | Out-Null
$locator = New-Object Windows.Devices.Geolocation.Geolocator
$locator.DesiredAccuracy = [Windows.Devices.Geolocation.PositionAccuracy]::Default

# 状态检查
$status = $locator.LocationStatus
if ($status -eq 'Disabled') {
    Write-Output "DISABLED"
    exit 0
}

$op = $locator.GetGeopositionAsync()
$t = 0
while (-not $op.IsCompleted -and $t -lt 80) {
    Start-Sleep -Milliseconds 150
    $t++
}
if ($op.IsCompleted) {
    $pos = $op.GetResults()
    $lat = $pos.Coordinate.Point.Position.Latitude
    $lng = $pos.Coordinate.Point.Position.Longitude
    if ($lat -eq 0.0 -and $lng -eq 0.0) {
        Write-Output "NODATA"
    } else {
        Write-Output "OK:$lat,$lng"
    }
} else {
    Write-Output "TIMEOUT"
}
