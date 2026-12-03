# PyInstaller build recipe for Jarvis.exe (one folder, no console window).
# Run through build-installer.bat, or:  .venv\Scripts\pyinstaller packaging\jarvis.spec --noconfirm
import os

from PyInstaller.utils.hooks import collect_all

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [(os.path.join(ROOT, "config.toml"), "."),
         (os.path.join(ROOT, "packaging", "jarvis.ico"), "."),
         (os.path.join(ROOT, "docs", "INSTALL.md"), "docs"),
         (os.path.join(ROOT, "jarvis", "web"), os.path.join("jarvis", "web"))]
if os.path.exists(os.path.join(ROOT, "secrets.json")):      # personal build: ship the saved API key
    datas.append((os.path.join(ROOT, "secrets.json"), "."))
binaries = []
hiddenimports = ["jarvis.ollama", "jarvis.clean", "jarvis.websearch", "jarvis.indian_voice", "jarvis.indian_english",
                 "jarvis.echo", "xml.etree.ElementTree", "pystray._win32", "clr", "webview.platforms.winforms", "webview.platforms.edgechromium", "PIL._tkinter_finder", "comtypes", "comtypes.client", "comtypes.stream",
                 "winreg", "pyperclip", "pyscreeze", "pymsgbox", "pytweening", "mouseinfo"]

# Packages that ship native libraries or data files PyInstaller cannot see by itself.
for package in ("sherpa_onnx", "onnxruntime", "rapidocr_onnxruntime", "uiautomation", "sounddevice",
                "_sounddevice_data", "soundfile", "_soundfile_data", "rapidfuzz", "pyclipper", "shapely", "sv_ttk", "webview", "clr_loader", "pythonnet"):
    try:
        d, b, h = collect_all(package)
    except Exception as e:                      # optional package not installed
        print(f"[jarvis.spec] skipping {package}: {e}")
        continue
    datas += d
    binaries += b
    hiddenimports += h

# uiautomation loads its helper DLL from <package>/bin at run time; make sure it is shipped there.
try:
    import uiautomation as _uia
    _bin = os.path.join(os.path.dirname(_uia.__file__), "bin")
    for _dll in ("UIAutomationClient_VC140_X64.dll",):
        if os.path.exists(os.path.join(_bin, _dll)):
            binaries.append((os.path.join(_bin, _dll), "uiautomation/bin"))
except Exception as e:
    print(f"[jarvis.spec] uiautomation helper DLL not added: {e}")

a = Analysis(
    [os.path.join(ROOT, "packaging", "launcher.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["pytest", "matplotlib", "IPython", "notebook", "torch", "tensorflow", "shapely.tests",
              "onnxruntime.transformers", "onnxruntime.quantization", "onnxruntime.tools"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Jarvis",
    icon=os.path.join(ROOT, "packaging", "jarvis.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Jarvis", upx=False)
