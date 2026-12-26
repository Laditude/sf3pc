"""The folder and file dialogs (Windows' own, through Windows PowerShell 5.1, which is on every Windows 10 and 11): the
bundle's Python has no tkinter and no ctypes, so the builder's pickers.py (tkinter) can't show one there.

Moved here from gui/server.py (pcapp, phase 1): setup's window uses pick(); pcapp's `pick` hook (the builder's /api/pick
fallback, D3) takes its first path.
"""
import os, base64, shutil, threading, subprocess
from .words import t


def find_app_browser():
    """Edge's (or Chrome's) program, for an app window (--app=URL): Edge's newer layout (EdgeCore\\<version>\\msedge.exe, the
    newest), else Program Files' or the user's Edge or Chrome; None when there is none. (Moved here from gui/server.py, 11 Dec
    2026: setup's window and the one app's front door, front.py, open their window the same way)"""
    import glob
    for env in ('PROGRAMFILES(X86)', 'PROGRAMFILES'):
        base = os.environ.get(env)
        found = sorted(glob.glob(os.path.join(base or '', 'Microsoft', 'EdgeCore', '*', 'msedge.exe')))
        if base and found: return found[-1]
    for env in ('PROGRAMFILES(X86)', 'PROGRAMFILES', 'LOCALAPPDATA'):
        base = os.environ.get(env)
        if not base: continue
        for rel in ('Microsoft\\Edge\\Application\\msedge.exe', 'Google\\Chrome\\Application\\chrome.exe'):
            p = os.path.join(base, rel)
            if os.path.isfile(p): return p
    return None


PICK_LOCK = threading.Lock()       # (a folder dialog is open for as long as the player takes: one at a time, never holding a job's lock)

PICK_PS = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$o = New-Object System.Windows.Forms.Form
$o.TopMost = $true; $o.ShowInTaskbar = $false; $o.StartPosition = 'CenterScreen'; $o.Size = New-Object System.Drawing.Size(1, 1)
$o.Opacity = 0; $o.Show(); $o.Activate()
$kind = $env:SF3_PICK_KIND; $start = $env:SF3_PICK_START
if ($kind -eq 'folder') {
  # (9 Dec 2026, the owner: the folder dialog should be the Explorer window the disc dialogs are.) Windows' own
  # file dialog in folder mode (PICK_CS); FolderBrowserDialog's tree only if that can't be made
  $done = $false
  try {
    Add-Type -TypeDefinition $env:SF3_PICK_CS -ErrorAction Stop
    if ($start -and (Test-Path -LiteralPath $start -PathType Leaf)) { $start = Split-Path -Parent $start }
    $p = [SF3FolderPick]::Pick($o.Handle, $env:SF3_PICK_TITLE, $start)
    if ($p) { [Console]::Out.Write($p) }
    $done = $true
  } catch { }
  if (-not $done) {
    $d = New-Object System.Windows.Forms.FolderBrowserDialog
    $d.Description = $env:SF3_PICK_TITLE; $d.ShowNewFolderButton = $true
    if ($start -and (Test-Path -LiteralPath $start)) { $d.SelectedPath = $start }
    if ($d.ShowDialog($o) -eq 'OK') { [Console]::Out.Write($d.SelectedPath) }
  }
} else {
  $d = New-Object System.Windows.Forms.OpenFileDialog
  $d.Title = $env:SF3_PICK_TITLE; $d.Filter = $env:SF3_PICK_FILTER; $d.Multiselect = ($kind -eq 'files')
  if ($start -and (Test-Path -LiteralPath $start)) { $d.InitialDirectory = $(if (Test-Path -LiteralPath $start -PathType Leaf) { Split-Path -Parent $start } else { $start }) }
  if ($d.ShowDialog($o) -eq 'OK') { [Console]::Out.Write(($d.FileNames -join "`n")) }
}
$o.Close()
'''


# the folder dialog (PICK_PS, kind 'folder'): Windows' file dialog with FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM |
# FOS_PATHMUSTEXIST, compiled by Add-Type (Windows PowerShell's own C# compiler); IFileDialog's methods in vtable order
PICK_CS = r'''
using System;
using System.Runtime.InteropServices;
public static class SF3FolderPick {
  [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")] class FileOpenDialogCo { }
  [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IFileDialog {
    [PreserveSig] int Show(IntPtr parent);
    void SetFileTypes(uint n, IntPtr specs);
    void SetFileTypeIndex(uint i);
    void GetFileTypeIndex(out uint i);
    void Advise(IntPtr events, out uint cookie);
    void Unadvise(uint cookie);
    void SetOptions(uint fos);
    void GetOptions(out uint fos);
    void SetDefaultFolder(IShellItem item);
    void SetFolder(IShellItem item);
    void GetFolder(out IShellItem item);
    void GetCurrentSelection(out IShellItem item);
    void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
    void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string name);
    void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
    void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
    void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
    void GetResult(out IShellItem item);
    void AddPlace(IShellItem item, int where);
    void SetDefaultExtension([MarshalAs(UnmanagedType.LPWStr)] string ext);
    void Close(int hr);
    void SetClientGuid(ref Guid guid);
    void ClearClientData();
    void SetFilter(IntPtr filter);
  }
  [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IShellItem {
    void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
    void GetParent(out IShellItem parent);
    void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name);
    void GetAttributes(uint mask, out uint attribs);
    void Compare(IShellItem other, uint hint, out int order);
  }
  [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
  static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, [MarshalAs(UnmanagedType.LPStruct)] Guid riid, out IShellItem item);
  public static string Pick(IntPtr owner, string title, string start) {
    IFileDialog d = (IFileDialog)new FileOpenDialogCo();
    uint o; d.GetOptions(out o);
    d.SetOptions(o | 0x20u | 0x40u | 0x800u);
    if (!String.IsNullOrEmpty(title)) d.SetTitle(title);
    if (!String.IsNullOrEmpty(start) && System.IO.Directory.Exists(start)) {
      IShellItem f; SHCreateItemFromParsingName(start, IntPtr.Zero, typeof(IShellItem).GUID, out f); d.SetFolder(f);
    }
    if (d.Show(owner) != 0) return null;
    IShellItem r; d.GetResult(out r);
    string p; r.GetDisplayName(0x80058000u, out p);
    return p;
  }
}
'''


def pick(kind, start='', title=''):
    """the paths the player chose ([] if cancelled). Windows' own dialogs through PowerShell (Windows PowerShell 5.1 is
    on every Windows 10 and 11), because the bundled python has no tkinter and no ctypes."""
    # (26 Dec 2026, the owner's request) a disc image as its .cue or as an .iso, and nothing else (no all-files row)
    flt = {'disc': t('msg.dialog.disc_images') + '|*.cue;*.iso',
           'files': t('msg.dialog.all_files') + '|*.*'}.get(kind, t('msg.dialog.all_files') + '|*.*')
    env = dict(os.environ, SF3_PICK_KIND='files' if kind == 'files' else ('folder' if kind == 'folder' else 'file'),
               SF3_PICK_START=start or '', SF3_PICK_TITLE=title or '', SF3_PICK_FILTER=flt, SF3_PICK_CS=PICK_CS)
    enc = base64.b64encode(PICK_PS.encode('utf-16-le')).decode()
    exe = shutil.which('powershell') or 'powershell.exe'
    with PICK_LOCK:
        r = subprocess.run([exe, '-NoProfile', '-NonInteractive', '-STA', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', enc],
                           capture_output=True, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if r.returncode != 0:
        raise RuntimeError(t('msg.dialog.no_dialog') + ' ' + r.stderr.decode('utf-8', 'replace')[-200:])
    return [os.path.normpath(x) for x in r.stdout.decode('utf-8', 'replace').split('\n') if x.strip()]
