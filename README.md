# o365-wine

Layer kompatibilitas berbasis Wine untuk menjalankan **Microsoft Office 365** (Word, Excel, PowerPoint, OneNote) secara langsung di Linux tanpa VM Windows dan tanpa wrapper web.

## Apa yang dilakukan `o365-wine`?

Stock Wine biasanya gagal saat menginstal atau menjalankan Microsoft 365 Click-to-Run karena masalah versi Wine, Direct2D, lisensi Windows SPP, DLL Click-to-Run yang tidak ditemukan, dan path file Linux. `o365-wine` mengotomatiskan seluruh layer kompatibilitasnya:

- **Runner Manager + Patched Wine 12 (`wine-o365`)**: Mendeteksi WineHQ, GE-Proton, dan Bottles/Soda, serta menyediakan runner **Wine 12 WoW64 ber-patch khusus Office 365** (`patches/wine-12.0-rc2/` + `scripts/build-patched-wine.sh`) yang memperbaiki 9 blocker utama di stock Wine 12 (`d2d1` SVG startup crash, `user32!CalculatePopupWindowPosition`, `combase!CoRegisterActivationFilter`, `kernel32!SetFileShortName`, `sppc` licensing queries, `kernelbase` App-V locale stack overflow, `crypt32` root-store semaphore deadlock + chain-engine race, `ieframe` `SID_STopLevelBrowser`/`IShellBrowser`, dan `wininet`/`winhttp` Office OAuth options untuk Microsoft Sign-In tanpa error `53u4r`/`12008`).
- **Isolated Prefix + Registry Patches + Wine Gecko**: Membuat prefix Windows 10 terisolasi dengan pengaturan hardware acceleration per-aplikasi (Word/PowerPoint `DisableHardwareAcceleration=1`, Excel `0` agar grid spreadsheet bersih), registrasi komponen MSI `MSPTLS.DLL` (mencegah Word startup error `(6)`), override DLL (`riched20`, `msxml6`, `gdiplus`, VC++ runtime), Wine Gecko x86/x86_64 + registrasi `mshtml.dll`, disable WAM & OneAuth broker (`DisableAADWAM`, `DisableMSAWAM`, `TestGate.DisableBrokerForOneAuth`), font smoothing + fallback metrik (`Calibri -> Carlito`, `Cambria -> Caladea`), dan mode lisensi **vNext token**.
- **Winetricks Orchestration & VFS Mirror**: Otomatis menjalankan `corefonts`, `msxml6`, `gdiplus`, menyalin `RICHED20.DLL` bawaan Office Click-to-Run (menghindari mirror `web.archive.org` yang sering timeout), serta menautkan direktori Click-to-Run VFS (`Office16`, `THEMES16`, `VBA`, `TEXTCONV`) ke `Common Files\Microsoft Shared`.
- **Office Deployment Tool (ODT)**: Mengunduh ODT resmi dari Microsoft, menghasilkan `configuration.xml`, dan menjalankan instalasi Click-to-Run dua tahap (download + configure) dengan cache yang bisa dilanjutkan.
- **Click-to-Run DLL Shim**: Otomatis menyalin `AppvIsvSubsystems*.dll`, `AppvIsvStream*.dll`, dan `C2R*.dll` ke folder `Office16` agar aplikasi Office tidak crash saat startup.
- **Integrasi Desktop Linux**: Translasi path Linux ke Wine (`o365-wine word ~/dokumen.docx`), pembuatan `.desktop` launcher + ikon SVG, perintah cepat (`o365-word`, `o365-excel`, `o365-powerpoint`, `o365-onenote`), dan asosiasi MIME opsional.

## Instalasi

### 1. Dependensi sistem (disarankan)

- **Ubuntu / Debian**:
  ```bash
  sudo apt install -y cabextract winbind libgnutls30 libfreetype6 fontconfig fonts-crosextra-carlito fonts-crosextra-caladea
  ```
- **Arch / EndeavourOS**:
  ```bash
  sudo pacman -S --needed cabextract samba gnutls freetype2 fontconfig ttf-carlito ttf-caladea
  ```
- **Fedora**:
  ```bash
  sudo dnf install -y cabextract samba-winbind-clients gnutls freetype fontconfig google-crosextra-carlito-fonts google-crosextra-caladea-fonts
  ```

### 2. Pasang `o365-wine`

```bash
git clone https://github.com/TitoTFP/o365-wine.git
cd o365-wine
./install.sh
```

> Tidak memerlukan dependensi Python eksternal (hanya Python 3.9+ standard library).

## Cara Pakai (Quickstart)

```bash
# 1. Cek kesiapan sistem
o365-wine doctor

# 2. Pasang runner Wine 12 WoW64 ber-patch Office 365 (disarankan)
o365-wine runner install wine-o365
# Atau build sendiri dari source + patch di repo ini:
#   ./scripts/build-patched-wine.sh

# 3. Instal Microsoft 365 (unduh via Office Deployment Tool + patch kompatibilitas + shortcut desktop)
o365-wine install
# Opsi populer:
#   o365-wine install --product O365ProPlusRetail --lang id-id --webview2 --set-defaults
#   o365-wine install --installer ~/Downloads/OfficeSetup.exe

# 4. Jalankan aplikasi Office
o365-wine word
o365-wine word ~/Documents/laporan.docx
o365-wine excel ~/Documents/data.xlsx
o365-wine powerpoint ~/Documents/presentasi.pptx
```

Atau langsung dari menu aplikasi Linux (GNOME / KDE) dan perintah cepat `o365-word`, `o365-excel`, `o365-powerpoint`, `o365-onenote`.

## Referensi Perintah

| Perintah | Fungsi |
|---|---|
| `o365-wine doctor` | Diagnostik sistem, runner, library, disk, dan status prefix |
| `o365-wine status` | Ringkasan prefix, runner aktif, aplikasi terpasang, dan patch registry |
| `o365-wine runner list` | Daftar semua runner Wine/GE-Proton/Soda yang terdeteksi |
| `o365-wine runner install [wine-o365\|wine-wow64\|wine-staging\|ge-proton]` | Unduh runner Wine (default: `wine-o365` ber-patch) |
| `o365-wine runner use <nama\|path>` | Pilih runner aktif |
| `o365-wine init` | Inisialisasi prefix, patch registry, dan winetricks saja |
| `o365-wine install [opsi]` | Instalasi penuh Microsoft 365 |
| `o365-wine word\|excel\|powerpoint\|onenote [file...]` | Jalankan aplikasi dengan translasi path Linux otomatis |
| `o365-wine repair` | Terapkan ulang patch registry & salin ulang DLL Click-to-Run (berguna setelah update Office) |
| `o365-wine desktop install [--set-defaults]` | Pasang `.desktop` entry, ikon, dan asosiasi file `.docx`/`.xlsx`/`.pptx` |
| `o365-wine desktop uninstall` | Hapus shortcut desktop tanpa menghapus Office |
| `o365-wine winecfg \| regedit \| shell` | Buka utilitas Wine di dalam prefix Office |
| `o365-wine config show \| set <key> <value>` | Lihat atau ubah konfigurasi permanen |

## Catatan Kompatibilitas

- **Lisensi**: Memerlukan akun Microsoft 365 aktif (Personal, Family, Business, atau Enterprise). Aktivasi memakai login akun Microsoft (vNext token). Untuk akun kantor/Enterprise yang memakai Shared Computer Activation, tambahkan `--sca`.
- **Login OAuth / 2FA**: Jika jendela sign-in Microsoft kosong, jalankan `o365-wine winetricks webview2`.
- **Outlook**: Masih eksperimental karena keterbatasan MAPI/WAM di Wine; secara default dikecualikan dari `configuration.xml` (Word, Excel, PowerPoint, dan OneNote adalah fokus utama).
- **Lisensi Volume/LTSC**: Key MAK/KMS bergantung pada Windows Software Protection Platform (SPP) yang belum diimplementasikan penuh di Wine.

## Lisensi

MIT
