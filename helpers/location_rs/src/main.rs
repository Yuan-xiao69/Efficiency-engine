// Hermes 位置获取工具
// 创建隐藏窗口 → 调 WinRT Geolocator → 输出坐标 → 退出
// 首次运行 Windows 弹授权框，之后静默

use std::time::Instant;
use windows::{
    core::*,
    Devices::Geolocation::Geolocator,
    Win32::{
        System::Com::{CoInitializeEx, CoUninitialize, COINIT_APARTMENTTHREADED},
        UI::WindowsAndMessaging::*,
    },
};

fn main() {
    let result = run();
    match result {
        Ok((lat, lng)) => println!("{},{}", lat, lng),
        Err(e) => eprintln!("ERROR:{}", e),
    }
}

fn run() -> Result<(f64, f64), String> {
    // 初始化 COM（STA 模式，WinRT 需要）
    unsafe {
        CoInitializeEx(None, COINIT_APARTMENTTHREADED)
            .map_err(|e| format!("COM init failed: {e}"))?;
    }

    // 使作用域结束时自动反初始化
    let _cleanup = scopeguard(|| unsafe { CoUninitialize() });

    // 创建隐藏窗口（提供消息泵）
    let class_name = w!("HermesLocWnd");
    let hinstance = unsafe { GetModuleHandleW(None) }
        .map_err(|e| format!("GetModuleHandle: {e}"))?;

    let wc = WNDCLASSW {
        lpfnWndProc: Some(DefWindowProcW),
        hInstance: hinstance.into(),
        lpszClassName: PCWSTR(class_name.as_ptr()),
        ..Default::default()
    };

    if unsafe { RegisterClassW(&wc) } == 0 {
        // 可能已经注册过，忽略
    }

    let _hwnd = unsafe {
        CreateWindowExW(
            WINDOW_EX_STYLE::default(),
            PCWSTR(class_name.as_ptr()),
            w!(""),
            WINDOW_STYLE::default(),
            0, 0, 1, 1, // 1x1 像素，不可见
            None, None, hinstance.into(), None,
        )
    };

    // 调 WinRT Geolocator
    let locator = Geolocator::new()
        .map_err(|e| format!("Geolocator: {e}"))?;
    locator
        .SetDesiredAccuracy(windows::Devices::Geolocation::PositionAccuracy::Default)
        .map_err(|e| format!("SetAccuracy: {e}"))?;

    let op = locator
        .GetGeopositionAsync()
        .map_err(|e| format!("GetPos: {e}"))?;

    // 消息泵循环，等待异步操作完成
    let deadline = Instant::now() + std::time::Duration::from_secs(15);

    loop {
        match op.Status() {
            Ok(status) => {
                let s: i32 = status.0;
                if s == 1 {
                    // Completed
                    let pos = op
                        .GetResults()
                        .map_err(|e| format!("GetResults: {e}"))?;
                    let coordinate = pos
                        .Coordinate()
                        .map_err(|e| format!("Coordinate: {e}"))?;
                    let point = coordinate
                        .Point()
                        .map_err(|e| format!("Point: {e}"))?;
                    let position = point
                        .Position()
                        .map_err(|e| format!("Position: {e}"))?;
                    return Ok((position.Latitude, position.Longitude));
                }
                if s == 2 {
                    // Canceled
                    return Err("CANCELED".into());
                }
                if s == 3 {
                    // Error
                    return Err("DENIED".into());
                }
            }
            Err(_) => return Err("STATUS_FAIL".into()),
        }

        if Instant::now() > deadline {
            return Err("TIMEOUT".into());
        }

        // 泵消息（WinRT 授权对话框需要）
        let mut msg = MSG::default();
        unsafe {
            while PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }

        std::thread::sleep(std::time::Duration::from_millis(50));
    }
}

/// 作用域退出时执行清理函数
fn scopeguard<F: FnOnce()>(f: F) -> impl Drop {
    struct Guard<F: FnOnce()>(Option<F>);
    impl<F: FnOnce()> Drop for Guard<F> {
        fn drop(&mut self) {
            if let Some(f) = self.0.take() {
                f();
            }
        }
    }
    Guard(Some(f))
}
