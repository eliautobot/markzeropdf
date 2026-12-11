"""Install the verified Windows x64 Whisper runtime and English model for MarkZeroPDF.

Run it as a script, or let the app run it: the Voice settings offer the same installation as a button."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import threading
import urllib.request
import zipfile

VERSION = "whisper-1.9.2-small.en-q5_1"
MODEL = "ggml-small.en-q5_1.bin"
PREVIEW_MODEL = "ggml-tiny.en-q5_1.bin"
PREVIEW_SHA = "c77c5766f1cef09b6b7d47f21b546cbddd4157886b3b5d6d4f709e91e66c7c2b"
VAD = "ggml-silero-v6.2.0.bin"
VAD_URL = "https://huggingface.co/ggml-org/whisper-vad/resolve/9ffd54a1e1ee413ddf265af9913beaf518d1639b/" + VAD
VAD_SHA = "2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987"
ARCHIVE = "https://github.com/ggml-org/whisper.cpp/releases/download/v1.9.2/whisper-bin-x64.zip"
WEIGHTS = "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/" + MODEL

PREVIEW_URL = WEIGHTS.rsplit("/",1)[0] + "/" + PREVIEW_MODEL


def location():
    """The folder that holds the speech engine and its models.

    MARKZERO_SPEECH names another one, for an engine shared by several users or kept beside the program."""
    chosen=os.environ.get("MARKZERO_SPEECH")
    if chosen:return Path(chosen)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local"/"share")/"MarkZeroPDF"/"speech"/VERSION


def say(text):
    print(text,flush=True)


def download(url, dest, checksum, report=say):
    """Fetch one component, reporting progress, and accept it only if its SHA-256 matches."""
    req=urllib.request.Request(url,headers={"User-Agent":"MarkZeroPDF-Speech/1.0"})
    digest=hashlib.sha256();done=0;shown=-1
    name=url.rsplit("/",1)[-1]
    with urllib.request.urlopen(req,timeout=180) as response,dest.open("wb") as out:
        total=int(response.headers.get("Content-Length") or 0)
        while chunk:=response.read(1024*1024):
            out.write(chunk);digest.update(chunk);done+=len(chunk)
            percent=done*100//total if total else done//(10*1024*1024)
            if percent//10!=shown:
                shown=percent//10
                report(f"  {name}: {done/1048576:.0f} MB"+(f" of {total/1048576:.0f} MB" if total else ""))
    if digest.hexdigest() != checksum:
        raise ValueError("Downloaded speech component failed its SHA-256 check.")


def install(report=say):
    """Download, verify and put in place the speech engine and its models. `report` receives each line of progress."""
    target=location()
    if (target/"whisper-cli.exe").is_file() and (target/MODEL).is_file():
        for name,url,checksum in ((VAD,VAD_URL,VAD_SHA),(PREVIEW_MODEL,PREVIEW_URL,PREVIEW_SHA)):
            if not (target/name).is_file():
                with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                    new=Path(tmp)/name;download(url,new,checksum,report);os.replace(new,target/name)
        report(f"Speech engine is installed. {target}")
        return
    if os.name!="nt":raise OSError("This installer supplies the Windows x64 speech runtime only.")
    report("Downloading the speech engine and its models, about 250 MB. This is needed once per computer.")
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        root=Path(temp); bundle=root/"bundle";bundle.mkdir()
        archive=root/"runtime.zip"
        download(ARCHIVE,archive,"49dcc16de826f20bd53d44f947a1ae49dfa81f86cad67a64d80820cb192d674a",report)
        with zipfile.ZipFile(archive) as z:
            cli=next(Path(n) for n in z.namelist() if Path(n).name=="whisper-cli.exe")
            for info in z.infolist():
                path=Path(info.filename)
                if path.parent==cli.parent and (path==cli or path.suffix.lower()==".dll"):
                    with z.open(info) as src,(bundle/path.name).open("wb") as out:shutil.copyfileobj(src,out)
        download(WEIGHTS,bundle/MODEL,"bfdff4894dcb76bbf647d56263ea2a96645423f1669176f4844a1bf8e478ad30",report)
        download(VAD_URL,bundle/VAD,VAD_SHA,report)
        download(PREVIEW_URL,bundle/PREVIEW_MODEL,PREVIEW_SHA,report)
        if target.exists():
            # An earlier install was interrupted or lost a file. Set it aside so the complete bundle takes its place.
            target.rename(root/"incomplete")
        bundle.rename(target)
    report(f"Installed {target}")


def main():
    try:install()
    except (OSError,ValueError,zipfile.BadZipFile) as exc:raise SystemExit(f"Speech recognition was not installed: {exc}")


# The same installation, started from the app's Voice settings. One runs at a time for the whole service.
PRIVATE={"voice_install","voice_install_status"}
JOB={"state":"idle","message":""}
JOB_LOCK=threading.Lock()


def status():
    with JOB_LOCK:return dict(JOB)


def start():
    """Begin installing in the background and say how it stands. A second request joins the one already running."""
    import dictation
    if not dictation.supported():
        return dict(state="failed",message=dictation.UNSUPPORTED)
    with JOB_LOCK:
        if JOB["state"]=="running":return dict(JOB)
        JOB.update(state="running",message="Starting the download…")
    def report(text):
        with JOB_LOCK:JOB["message"]=text.strip()
    def work():
        try:
            install(report)
            outcome=dict(state="done",message="Speech recognition is installed on this computer.")
        except (OSError,ValueError,zipfile.BadZipFile) as exc:
            outcome=dict(state="failed",message=f"Speech recognition was not installed: {exc}. Check the internet connection and try again.")
        with JOB_LOCK:JOB.update(outcome)
    threading.Thread(target=work,name="markzeropdf-speech-install",daemon=True).start()
    return status()


def operation(op):
    return start() if op=="voice_install" else status()


if __name__=="__main__":main()

