using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace SpeakHost
{
    internal static class NativeMethods
    {
        public const int WM_NCLBUTTONDOWN = 0x00A1;
        public const int WM_APP_SHOW = 0x8001;
        public const int WM_APP_QUIT = 0x8002;
        public const int WM_GETMINMAXINFO = 0x0024;

        public const int HTCAPTION = 2;
        public const int HTLEFT = 10;
        public const int HTRIGHT = 11;
        public const int HTTOP = 12;
        public const int HTTOPLEFT = 13;
        public const int HTTOPRIGHT = 14;
        public const int HTBOTTOM = 15;
        public const int HTBOTTOMLEFT = 16;
        public const int HTBOTTOMRIGHT = 17;

        public const int DWMWA_USE_IMMERSIVE_DARK_MODE = 20;
        public const int DWMWA_WINDOW_CORNER_PREFERENCE = 33;
        public const int DWMWA_BORDER_COLOR = 34;
        public const int DWMWCP_ROUND = 2;

        public const uint SW_RESTORE = 9;
        public const uint MONITOR_DEFAULTTONEAREST = 2;

        [StructLayout(LayoutKind.Sequential)]
        public struct POINT { public int x; public int y; }

        [StructLayout(LayoutKind.Sequential)]
        public struct RECT { public int left, top, right, bottom; }

        [StructLayout(LayoutKind.Sequential)]
        public struct MINMAXINFO
        {
            public POINT ptReserved;
            public POINT ptMaxSize;
            public POINT ptMaxPosition;
            public POINT ptMinTrackSize;
            public POINT ptMaxTrackSize;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct MONITORINFO
        {
            public int cbSize;
            public RECT rcMonitor;
            public RECT rcWork;
            public uint dwFlags;
        }

        [DllImport("user32.dll")] public static extern bool ReleaseCapture();
        [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr hWnd, int Msg, IntPtr wParam, IntPtr lParam);
        [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hWnd, int Msg, IntPtr wParam, IntPtr lParam);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindowW(string lpClassName, string lpWindowName);
        [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, uint nCmdShow);
        [DllImport("user32.dll")] public static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint dwFlags);
        [DllImport("user32.dll")] public static extern bool GetMonitorInfo(IntPtr hMonitor, ref MONITORINFO lpmi);
        [DllImport("user32.dll")] public static extern IntPtr SetProcessDpiAwarenessContext(IntPtr value);
        [DllImport("dwmapi.dll")] public static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);
        [DllImport("shell32.dll", CharSet = CharSet.Unicode)] public static extern int SetCurrentProcessExplicitAppUserModelID(string AppID);
    }

    internal sealed class StudioForm : Form
    {
        private readonly string _url;
        private readonly string _userDataDir;
        private readonly bool _startHidden;
        private readonly int _parentPid;
        private WebView2 _webView;
        private bool _allowClose;
        private System.Windows.Forms.Timer _parentTimer;
        private System.Windows.Forms.Timer _suspendTimer;

        public StudioForm(string url, string userDataDir, bool startHidden, int parentPid)
        {
            _url = url;
            _userDataDir = userDataDir;
            _startHidden = startHidden;
            _parentPid = parentPid;

            Text = "Speak";
            Name = "SpeakNativeStudio";
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.CenterScreen;
            Size = new Size(1280, 820);
            MinimumSize = new Size(960, 620);
            WindowState = FormWindowState.Maximized;
            BackColor = Color.FromArgb(22, 28, 33); // #161C21 (--canvas-surface)
            DoubleBuffered = true;
            ShowInTaskbar = true;

            try
            {
                string ico = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "assets", "speak.ico");
                if (File.Exists(ico)) Icon = new Icon(ico);
            }
            catch { }

            _webView = new WebView2
            {
                Dock = DockStyle.Fill,
                DefaultBackgroundColor = Color.FromArgb(22, 28, 33)
            };
            Controls.Add(_webView);

            Load += async (s, e) => await InitializeWebViewAsync();
            Shown += (s, e) =>
            {
                if (!_startHidden && WindowState != FormWindowState.Maximized)
                {
                    WindowState = FormWindowState.Maximized;
                }
                NotifyWindowState();
            };
            FormClosing += (s, e) =>
            {
                if (!_allowClose && e.CloseReason == CloseReason.UserClosing)
                {
                    e.Cancel = true;
                    HideToTray();
                }
            };
            Resize += (s, e) => NotifyWindowState();

            _suspendTimer = new System.Windows.Forms.Timer { Interval = 2500 };
            _suspendTimer.Tick += async (s, e) =>
            {
                _suspendTimer.Stop();
                if (!Visible && _webView != null && _webView.CoreWebView2 != null)
                {
                    try { await _webView.CoreWebView2.TrySuspendAsync(); } catch { }
                }
            };

            if (_parentPid > 0)
            {
                _parentTimer = new System.Windows.Forms.Timer { Interval = 1500 };
                _parentTimer.Tick += (s, e) =>
                {
                    try
                    {
                        var proc = Process.GetProcessById(_parentPid);
                        if (proc.HasExited) ForceQuit();
                    }
                    catch
                    {
                        ForceQuit();
                    }
                };
                _parentTimer.Start();
            }
        }

        protected override void SetVisibleCore(bool value)
        {
            if (_startHidden && !IsHandleCreated)
            {
                CreateHandle();
                base.SetVisibleCore(false);
                return;
            }
            base.SetVisibleCore(value);
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            ApplyDwm(true);
        }

        private void ApplyDwm(bool dark)
        {
            try
            {
                int darkMode = dark ? 1 : 0;
                NativeMethods.DwmSetWindowAttribute(Handle, NativeMethods.DWMWA_USE_IMMERSIVE_DARK_MODE, ref darkMode, sizeof(int));
                int corner = NativeMethods.DWMWCP_ROUND;
                NativeMethods.DwmSetWindowAttribute(Handle, NativeMethods.DWMWA_WINDOW_CORNER_PREFERENCE, ref corner, sizeof(int));
                // 0x00BBGGRR: #3D4A55 in dark, #B8C2BD in light
                int border = dark ? 0x00554A3D : 0x00BDC2B8;
                NativeMethods.DwmSetWindowAttribute(Handle, NativeMethods.DWMWA_BORDER_COLOR, ref border, sizeof(int));
                BackColor = dark ? Color.FromArgb(22, 28, 33) : Color.FromArgb(211, 217, 212);
                if (_webView != null) _webView.DefaultBackgroundColor = BackColor;
            }
            catch { }
        }

        private async Task InitializeWebViewAsync()
        {
            try
            {
                Directory.CreateDirectory(_userDataDir);
                var env = await CoreWebView2Environment.CreateAsync(null, _userDataDir);
                await _webView.EnsureCoreWebView2Async(env);
                var core = _webView.CoreWebView2;
                core.Settings.AreDefaultContextMenusEnabled = false;
                core.Settings.AreBrowserAcceleratorKeysEnabled = false;
                core.Settings.IsZoomControlEnabled = false;
                core.Settings.IsStatusBarEnabled = false;
                core.Settings.IsBuiltInErrorPageEnabled = false;
                core.Settings.AreDevToolsEnabled = false;
                core.WebMessageReceived += OnWebMessageReceived;
                core.NavigationCompleted += (s, e) => NotifyWindowState();
                core.Navigate(_url);
            }
            catch (Exception ex)
            {
                MessageBox.Show("Speak WebView2 initialization failed: " + ex.Message, "Speak", MessageBoxButtons.OK, MessageBoxIcon.Error);
                ForceQuit();
            }
        }

        private void OnWebMessageReceived(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            string msg;
            try { msg = e.TryGetWebMessageAsString(); }
            catch { return; }
            if (string.IsNullOrEmpty(msg)) return;

            if (msg == "drag")
            {
                NativeMethods.ReleaseCapture();
                NativeMethods.SendMessage(Handle, NativeMethods.WM_NCLBUTTONDOWN, (IntPtr)NativeMethods.HTCAPTION, IntPtr.Zero);
            }
            else if (msg == "minimize")
            {
                WindowState = FormWindowState.Minimized;
            }
            else if (msg == "maximize")
            {
                WindowState = WindowState == FormWindowState.Maximized ? FormWindowState.Normal : FormWindowState.Maximized;
                NotifyWindowState();
            }
            else if (msg == "close")
            {
                HideToTray();
            }
            else if (msg == "quit")
            {
                ForceQuit();
            }
            else if (msg == "theme:dark")
            {
                ApplyDwm(true);
            }
            else if (msg == "theme:light")
            {
                ApplyDwm(false);
            }
            else if (msg == "pick-audio")
            {
                using (var dlg = new OpenFileDialog())
                {
                    dlg.Title = "Select meeting audio file";
                    dlg.Filter = "Audio files (*.wav;*.mp3;*.m4a;*.flac;*.ogg)|*.wav;*.mp3;*.m4a;*.flac;*.ogg|All files (*.*)|*.*";
                    if (dlg.ShowDialog(this) == DialogResult.OK && !string.IsNullOrEmpty(dlg.FileName))
                    {
                        string escaped = dlg.FileName.Replace("\\", "\\\\").Replace("\"", "\\\"");
                        _webView.CoreWebView2.ExecuteScriptAsync("window.dispatchEvent(new CustomEvent('sv:audio-picked',{detail:\"" + escaped + "\"}));");
                    }
                }
            }
            else if (msg.StartsWith("resize:", StringComparison.Ordinal))
            {
                int ht = 0;
                switch (msg.Substring(7))
                {
                    case "left": ht = NativeMethods.HTLEFT; break;
                    case "right": ht = NativeMethods.HTRIGHT; break;
                    case "top": ht = NativeMethods.HTTOP; break;
                    case "bottom": ht = NativeMethods.HTBOTTOM; break;
                    case "topleft": ht = NativeMethods.HTTOPLEFT; break;
                    case "topright": ht = NativeMethods.HTTOPRIGHT; break;
                    case "bottomleft": ht = NativeMethods.HTBOTTOMLEFT; break;
                    case "bottomright": ht = NativeMethods.HTBOTTOMRIGHT; break;
                }
                if (ht != 0 && WindowState == FormWindowState.Normal)
                {
                    NativeMethods.ReleaseCapture();
                    NativeMethods.SendMessage(Handle, NativeMethods.WM_NCLBUTTONDOWN, (IntPtr)ht, IntPtr.Zero);
                }
            }
        }

        private void NotifyWindowState()
        {
            try
            {
                if (_webView != null && _webView.CoreWebView2 != null)
                {
                    string max = WindowState == FormWindowState.Maximized ? "true" : "false";
                    _webView.CoreWebView2.ExecuteScriptAsync("window.dispatchEvent(new CustomEvent('sv:window-state',{detail:{maximized:" + max + "}}));");
                }
            }
            catch { }
        }

        private void HideToTray()
        {
            Hide();
            if (_suspendTimer != null)
            {
                _suspendTimer.Stop();
                _suspendTimer.Start();
            }
        }

        private void ShowAndFocus()
        {
            if (_suspendTimer != null) _suspendTimer.Stop();
            if (_webView != null && _webView.CoreWebView2 != null)
            {
                try { _webView.CoreWebView2.Resume(); } catch { }
            }
            if (!Visible) Show();
            if (WindowState == FormWindowState.Minimized)
            {
                WindowState = FormWindowState.Maximized;
            }
            Activate();
            BringToFront();
            NativeMethods.SetForegroundWindow(Handle);
            NotifyWindowState();
        }

        private void ForceQuit()
        {
            _allowClose = true;
            if (_parentTimer != null) _parentTimer.Stop();
            if (_suspendTimer != null) _suspendTimer.Stop();
            Close();
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == NativeMethods.WM_APP_SHOW)
            {
                ShowAndFocus();
                return;
            }
            if (m.Msg == NativeMethods.WM_APP_QUIT)
            {
                ForceQuit();
                return;
            }
            if (m.Msg == NativeMethods.WM_GETMINMAXINFO)
            {
                // Ensure maximized frameless window respects the Windows taskbar work area
                var mmi = (NativeMethods.MINMAXINFO)Marshal.PtrToStructure(m.LParam, typeof(NativeMethods.MINMAXINFO));
                IntPtr mon = NativeMethods.MonitorFromWindow(Handle, NativeMethods.MONITOR_DEFAULTTONEAREST);
                if (mon != IntPtr.Zero)
                {
                    var mi = new NativeMethods.MONITORINFO { cbSize = Marshal.SizeOf(typeof(NativeMethods.MONITORINFO)) };
                    if (NativeMethods.GetMonitorInfo(mon, ref mi))
                    {
                        mmi.ptMaxPosition.x = mi.rcWork.left - mi.rcMonitor.left;
                        mmi.ptMaxPosition.y = mi.rcWork.top - mi.rcMonitor.top;
                        mmi.ptMaxSize.x = mi.rcWork.right - mi.rcWork.left;
                        mmi.ptMaxSize.y = mi.rcWork.bottom - mi.rcWork.top;
                        Marshal.StructureToPtr(mmi, m.LParam, true);
                    }
                }
                return;
            }
            base.WndProc(ref m);
        }
    }

    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            try { NativeMethods.SetProcessDpiAwarenessContext((IntPtr)(-4)); } catch { }
            try { NativeMethods.SetCurrentProcessExplicitAppUserModelID("XWSpace.Speak"); } catch { }

            string url = null;
            string dataDir = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "data", "webview_profile");
            bool hidden = false;
            int parentPid = 0;

            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--url" && i + 1 < args.Length) url = args[++i];
                else if (args[i] == "--data-dir" && i + 1 < args.Length) dataDir = args[++i];
                else if (args[i] == "--hidden") hidden = true;
                else if (args[i] == "--parent-pid" && i + 1 < args.Length) int.TryParse(args[++i], out parentPid);
            }

            // Direct double-click launcher mode: focus existing Speak window or launch Python backend silently
            if (string.IsNullOrEmpty(url))
            {
                IntPtr existing = NativeMethods.FindWindowW(null, "Speak");
                if (existing != IntPtr.Zero)
                {
                    NativeMethods.PostMessage(existing, NativeMethods.WM_APP_SHOW, IntPtr.Zero, IntPtr.Zero);
                    return 0;
                }
                string baseDir = AppDomain.CurrentDomain.BaseDirectory;
                string pyw = Path.Combine(baseDir, "speak.pyw");
                string py = Path.Combine(baseDir, "speak.py");
                string script = File.Exists(pyw) ? pyw : py;
                string venvPyw = Path.Combine(baseDir, ".venv", "Scripts", "pythonw.exe");
                string venvPy = Path.Combine(baseDir, ".venv", "Scripts", "python.exe");
                string launcher = File.Exists(venvPyw) ? venvPyw : "pythonw.exe";
                var psi = new ProcessStartInfo
                {
                    FileName = launcher,
                    Arguments = "-X utf8 \"" + script + "\"",
                    WorkingDirectory = baseDir,
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                try
                {
                    Process.Start(psi);
                }
                catch
                {
                    psi.FileName = File.Exists(venvPy) ? venvPy : "python.exe";
                    Process.Start(psi);
                }
                return 0;
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new StudioForm(url, dataDir, hidden, parentPid));
            return 0;
        }
    }
}
