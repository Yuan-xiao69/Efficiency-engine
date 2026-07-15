// get_location.swift — macOS CoreLocation helper
// 编译: swiftc get_location.swift -o hermes_location_macos
// 放到 hermes_location_macos 到 PATH 或效率引擎 helpers/ 目录
//
// 输出格式: "latitude,longitude" (如 "34.0522,-118.2437")
// 定位失败时 exit code 非 0

import CoreLocation

class Delegate: NSObject, CLLocationManagerDelegate {
    let semaphore = DispatchSemaphore(value: 0)
    var location: CLLocation?

    func locationManager(_ manager: CLLocationManager,
                         didUpdateLocations locations: [CLLocation]) {
        self.location = locations.last
        self.semaphore.signal()
    }

    func locationManager(_ manager: CLLocationManager,
                         didFailWithError error: Error) {
        self.semaphore.signal()
    }
}

let manager = CLLocationManager()
let delegate = Delegate()
manager.delegate = delegate
manager.desiredAccuracy = kCLLocationAccuracyKilometer

let status = CLLocationManager.authorizationStatus()
if status == .notDetermined {
    manager.requestWhenInUseAuthorization()
}

manager.startUpdatingLocation()
_ = delegate.semaphore.wait(timeout: .now() + 10)
manager.stopUpdatingLocation()

if let loc = delegate.location {
    let lat = loc.coordinate.latitude
    let lng = loc.coordinate.longitude
    if lat != 0.0 || lng != 0.0 {
        print("\(lat),\(lng)")
        exit(0)
    }
}
exit(1)
