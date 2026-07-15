using System;
using System.Windows.Forms;
using Windows.Devices.Geolocation;
using Windows.Foundation;

static class Program
{
    [STAThread]
    static void Main()
    {
        var form = new Form
        {
            Text = "Hermes - 位置授权",
            Width = 340, Height = 200,
            StartPosition = FormStartPosition.CenterScreen,
            FormBorderStyle = FormBorderStyle.FixedDialog,
            MaximizeBox = false, MinimizeBox = false,
            TopMost = true,
        };

        var label = new Label
        {
            Text = "Hermes 需要获取你的位置信息\n用于自动判断时区和天气",
            AutoSize = true,
            Location = new System.Drawing.Point(24, 16),
        };

        var statusLabel = new Label
        {
            Text = "",
            AutoSize = true,
            Location = new System.Drawing.Point(24, 55),
            MaximumSize = new System.Drawing.Size(290, 60),
        };

        var button = new Button
        {
            Text = "授权",
            Width = 90, Height = 30,
            Location = new System.Drawing.Point(120, 110),
        };

        button.Click += (s, e) =>
        {
            button.Enabled = false;
            statusLabel.Text = "正在获取位置...";
            Application.DoEvents();
            TryGet(statusLabel, button, form);
        };

        form.Controls.Add(label);
        form.Controls.Add(statusLabel);
        form.Controls.Add(button);
        Application.Run(form);
    }

    static bool TryGet(Label status, Button btn, Form form)
    {
        try
        {
            var locator = new Geolocator
            {
                DesiredAccuracy = PositionAccuracy.Default,
            };

            status.Text = "定位器已创建\nLocationStatus: " + locator.LocationStatus;
            Application.DoEvents();

            var op = locator.GetGeopositionAsync();
            status.Text += "\n正在等待系统响应...";
            Application.DoEvents();

            var deadline = Environment.TickCount + 15000;

            while (op.Status == AsyncStatus.Started)
            {
                if (Environment.TickCount > deadline) break;
                Application.DoEvents();
                System.Threading.Thread.Sleep(100);
            }

            status.Text += "\n状态: " + op.Status;

            if (op.Status == AsyncStatus.Completed)
            {
                var pos = op.GetResults();
                var pt = pos.Coordinate.Point.Position;
                status.Text += "\nOK: " + pt.Latitude + ", " + pt.Longitude;
                Application.DoEvents();
                Console.WriteLine("{0},{1}", pt.Latitude, pt.Longitude);
                System.Threading.Thread.Sleep(1000);
                form.Close();
                return true;
            }
            else if (op.Status == AsyncStatus.Error)
            {
                try { op.GetResults(); }
                catch (Exception ex) { status.Text += "\n错误: " + ex.Message; }
            }
            else if (op.Status == AsyncStatus.Canceled)
            {
                status.Text += "\n操作已取消";
            }
            else
            {
                status.Text += "\n超时 (LocStatus=" + locator.LocationStatus + ")";
            }
        }
        catch (Exception ex)
        {
            status.Text = "异常: " + ex.GetType().Name + "\n" + ex.Message;
        }

        if (btn != null) btn.Enabled = true;
        return false;
    }
}
