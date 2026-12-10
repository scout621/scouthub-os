# SCOUTHUB OS 1.0 "Pathfinder"

**Easier to use, safer to trust, simpler to recover.**

SCOUTHUB OS is a PC operating system built the way the SCOUTHUB blueprint describes. It uses a proven
base for the low-level parts and adds its own layer for everything people see:

- **The base is Fedora Kinoite 45.** That gives you the Linux kernel and drivers, a read-only system
  image that updates as a whole and can roll back, the Btrfs file system, sandboxed Flatpak apps,
  KDE Plasma and Secure Boot support.
- **The SCOUTHUB layer adds** Rewind, the offline Assistant, offline dictation, Plain-English
  Diagnostics, Permission Leases, Safe Open, Focus, Project Capsules, Workspace Transfer, Offline
  Packs, Work/Personal spaces, Install Receipts, Resource Controls, Source Trail, Switch Check, the
  command palette, automatic rollback after a failed update, signed updates, and SCOUTHUB's own logo
  and wallpaper.

See **FEATURE-STATUS.md** for exactly which blueprint features are built and their limits.

> Status: the code passes 63 automated tests. The desktop app and system integration have
> not yet been tested on real PCs. Treat this as a first release candidate: try it on a spare
> external drive first.

---

## What's in this folder

| Path | What it is |
|---|---|
| `Containerfile` | The image recipe: Fedora Kinoite 45 plus the SCOUTHUB layer |
| `build_files/build.sh` | Installs packages, applies branding, enables services (runs during the build) |
| `system_files/` | Everything copied into the OS: the SCOUTHUB apps, services and settings |
| `system_files/usr/lib/scouthub/scouthub/` | The SCOUTHUB Python code (core features and the user interface) |
| `windows/SwitchCheck.ps1` | Run it on an old Windows PC to see which programs will work |
| `rescue/scouthub-rescue-copy.sh` | Copies your files off a SCOUTHUB drive that won't start, from any live USB |
| `tests/` | Automated tests (`python3 -m pytest`) |
| `.github/workflows/build.yml` | Builds and publishes the image automatically on GitHub |

---

## 1. Build the SCOUTHUB image

### Option A: GitHub builds it for you (easiest)

1. Create a GitHub repository and upload this folder into it (keep the `.github` folder).
2. GitHub Actions runs the tests, builds the image and publishes it as
   `ghcr.io/<your-github-name>/scouthub-os:latest`. The first build takes about 20 to 40 minutes.
3. On GitHub, open **Packages → scouthub-os → Package settings** and set the visibility to
   **Public**, so your PCs can download it without signing in.

The image is rebuilt every week, so it picks up Fedora's security updates.

### Option B: Build it on your own PC

You need Podman. It comes with Fedora and is available on other Linux systems.

```bash
sudo podman build -t localhost/scouthub-os:latest .
```

---

## 2. Install SCOUTHUB OS onto an external HDD

The proven route is to install Fedora Kinoite 45 onto the external drive, then switch that system to
the SCOUTHUB image.

1. **Make an installer USB.** Download **Fedora Kinoite 45** from fedoraproject.org (Atomic Desktops →
   Kinoite) and write it to a USB stick with Fedora Media Writer or balenaEtcher.
2. **Plug in the external HDD** and boot the PC from the installer USB.
3. **Choose the right disk.** Under *Installation Destination*, select **only the external HDD** and
   deselect the PC's internal disk. This keeps the internal disk untouched and puts the boot loader on
   the external drive.
4. **Turn on encryption.** Choose automatic partitioning and tick **Encrypt my data** (recommended).
   Then install.
5. **Boot from the HDD.** Restart, press the boot menu key (F12, F11, F8 or Esc) and choose the
   external drive. Finish the first-start setup and create your account.
6. **Switch to SCOUTHUB.** Open *Konsole* and run:

   ```bash
   sudo rpm-ostree rebase ostree-unverified-registry:ghcr.io/<your-github-name>/scouthub-os:latest
   systemctl reboot
   ```

   If you built the image locally (Option B) on this same system, use this instead:

   ```bash
   sudo rpm-ostree rebase ostree-unverified-image:containers-storage:localhost/scouthub-os:latest
   ```

After the restart, the boot menu shows SCOUTHUB OS, SCOUTHUB Home opens with a welcome banner, and
Rewind starts saving your files within 15 minutes.

**Booting on other PCs:** Fedora's signed boot loader works with Secure Boot, and Fedora also
installs a fallback copy that most PCs find automatically. If a PC doesn't list the drive in its boot
menu, choose *Boot from file* → `EFI/BOOT/BOOTX64.EFI` on the drive.

**Updates:** new SCOUTHUB versions download in the background and are used at the next restart. The
previous version always stays in the boot menu. If a new version fails its start-up health check,
SCOUTHUB switches back automatically.

---

## 3. Using SCOUTHUB

| To… | Do this |
|---|---|
| Open the home screen | **SCOUTHUB Home** in the app menu |
| Search or ask anything | Press **Meta+Space** (the Windows key + Space) for the command palette |
| Let the Assistant search your files | Home → **Assistant** → *Add folder…* |
| Get an old version of a file | Home → **Rewind** → *Choose file…* → *Restore a copy* |
| Undo a system update | Home → **Rewind** → *Go back to this version*, or pick the previous version in the boot menu |
| Fix a problem | Home → **Diagnostics** |
| Give an app the camera for 1 hour | Home → **Apps** → open the app → *Allow for… 1 hour* → *Camera and mic* |
| Block an app's internet | Home → **Apps** → open the app → *Block internet* |
| Open a suspicious file | Home → **Tools** → *Safe Open* |
| Quiet notifications | Home → **Tools** → *Focus*, or ask “focus for 90 minutes” |
| Move a project to another PC | Home → **Tools** → *Move a project…* |
| Check a Windows PC before switching | Run `windows/SwitchCheck.ps1` on it, then Home → **Tools** → *Switch Check* |
| Dictate instead of typing | Press **Meta+H**, speak, press **Meta+H** again, then paste with Ctrl+V |
| Get ready for a trip without internet | Home → **Tools** → *Offline Pack* → *New pack…* |
| Keep work and personal apart | Home → **Tools** → *Spaces* → *New space…* |
| Restore a whole folder | Home → **Rewind** → *Choose folder…* |
| Undo a settings change | Home → **Rewind** → find “Settings changed” → *Put back the earlier setting* |

Every feature is also available as a command. Run `scouthub --help` for the full list, for example
`scouthub ask "set volume to 30%"` or `scouthub diag network`.

If Meta+Space or Meta+H doesn't respond, go to *System Settings → Shortcuts → Add New → Application →
SCOUTHUB Command Palette* (or *SCOUTHUB Dictation*) and set the key there.

### Dictation

Dictation turns speech into text on this PC with whisper.cpp. On Home → **Tools** → *Dictation*,
download the *Whisper base* model (148 MB, MIT license, about 100 languages). The text is copied to the
clipboard and a notification shows it, ready to paste into any app.

### The optional language model

The Assistant works without a model: it can search files, find settings, explain errors and take
approved actions. A model is only needed for summaries and answers about documents. On the
**Assistant** page you can download *Qwen2.5 1.5B Instruct* (1.12 GB, Apache-2.0 license). It runs only
on this PC, listens only on 127.0.0.1, and unloads itself when idle. The *Battery and speed* setting
controls how many processor cores it uses.

If the Fedora release doesn't include `llama-cpp`, the page says the engine isn't installed. In that
case, add `llama-server` to the image (see `build_files/build.sh`).

### Signed updates (recommended before sharing SCOUTHUB)

Signing means PCs only accept updates made with your private key.

1. Install cosign and run `cosign generate-key-pair` (leave the password empty).
2. Put `cosign.pub` into `build_files/cosign.pub` and commit it.
3. On GitHub, open **Settings → Secrets and variables → Actions**. Add a secret named `SIGNING_SECRET`
   containing the full text of `cosign.key`. Never commit `cosign.key` itself.
4. After the next build, switch each PC to the signed image once:

   ```bash
   sudo rpm-ostree rebase ostree-image-signed:docker://ghcr.io/<your-github-name>/scouthub-os:latest
   ```

From then on, unsigned or tampered updates are refused.

---

## 4. If SCOUTHUB won't start

1. **Previous version.** At the boot menu, choose the previous SCOUTHUB entry. Your files are
   unaffected.
2. **Copy your files off the drive.** Boot any Fedora live USB, copy `rescue/scouthub-rescue-copy.sh`
   onto it, and run:

   ```bash
   sudo bash scouthub-rescue-copy.sh /run/media/liveuser/BACKUP
   ```

   It unlocks the drive (asking for your disk password), opens it read-only, and lets you copy either
   your current files or an earlier Rewind point in time.

---

## 5. Development

```bash
python3 -m pytest -q          # 63 tests: core features, the interface (with a stand-in GTK) and static checks
```

To run SCOUTHUB Home from source on a Linux desktop with GTK 4 and libadwaita installed:

```bash
PYTHONPATH=system_files/usr/lib/scouthub python3 -m scouthub.cli home
```

### Publishing SCOUTHUB publicly

The SCOUTHUB image is based on Fedora, which is allowed. SCOUTHUB ships its own logo (shown in *About
this System*) and wallpaper. Before you distribute it widely, also replace the remaining Fedora logos
(for example the boot screen), follow Fedora's trademark guidelines, and turn on signed updates.

## License

The SCOUTHUB code in this folder is licensed under the MIT license (see LICENSE). Fedora and the apps
it includes keep their own licenses.
