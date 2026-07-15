[Windows.Devices.Geolocation.Geolocator, Windows.Devices.Geolocation, ContentType = WindowsRuntime] | Out-Null
$locator = New-Object Windows.Devices.Geolocation.Geolocator
Write-Output "LocationStatus: $($locator.LocationStatus)"
Write-Output "DesiredAccuracy: $($locator.DesiredAccuracy)"
