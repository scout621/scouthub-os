# SCOUTHUB OS 1.0: feature status against the blueprint

**Built** means the feature is implemented and its logic is covered by automated tests.
**Basic** means a working first version with the limits listed.
**Not yet** means the feature isn't built.

Nothing here has been tested on real PCs yet. See "What still needs doing" at the end.

## Signature features

| # | Feature | Status | How it works in 1.0 | Limits |
|---|---|---|---|---|
| 1 | Offline AI assistant | **Built** | Finds files by description (with month and “last week” filters), finds settings by the outcome you want (including SCOUTHUB's own pages), explains error messages, and proposes actions from a fixed list (volume, mute, dark or light look, focus, blocking an app's internet). Every action shows an approval card and can be undone. Online questions are labelled and never fetched. You choose which folders it may read. The optional local model (1.5B) answers questions about documents with citations, listens on 127.0.0.1 only, follows the battery setting and unloads when idle. Offline dictation (Meta+H) uses whisper.cpp. | One language-model size in the catalog. No live captions. Dictated text is copied for pasting rather than typed directly. |
| 2 | Computer Rewind | **Built** | Home folders are saved every 15 minutes and before each system update, using Btrfs snapshots. Old snapshots are thinned to hourly, daily, then weekly. Earlier versions of files and whole folders can be restored as copies (never overwriting). The timeline shows system versions (roll back), app updates (roll back), settings changes (put back the earlier setting) and file saves. | Settings changes are tracked for KDE's main settings files. Some setting restores need a log-out to fully apply. |
| 3 | Project Capsules | **Basic** | Saves the files used in the last 3 hours (or chosen files, folders, web pages and apps) and reopens them together. | Doesn't restore window positions or capture browser tabs automatically. |
| 4 | Focus Firewall | **Basic** | Timed Do Not Disturb that ends automatically. Which apps may still interrupt is set per app in KDE's notification settings. | No exceptions per person yet. |
| 5 | Offline Pack | **Built** | Copies files that live on network shares or removable drives into the pack. Saves web pages as single HTML files with their images and styles built in (scripts removed). Checks chosen apps. Writes a report: ready, copied, saved, works partly offline, not available. | Pages that need a sign-in or play video can't be saved. |
| 6 | Plain-English Diagnostics | **Built** | Checks startup (firmware time, slow services with fixes, autostart apps), network (names whether the fault is the PC, the router, DNS or the internet), battery health, memory pressure, storage, drive health (SMART, including NVMe) and heat and fans. Saves a health report with private details removed. | Drives behind some USB adapters don't report health. |
| 7 | Permission Leases | **Built** (Flatpak apps) | Camera and microphone, one folder, or internet access for 1 hour, until the end of today, 1 week, or until removed. When the last lease for an app ends, its original permissions are restored exactly. | Takes effect when the app next starts. Doesn't cover non-Flatpak apps. |
| 8 | Safe Open | **Built** | Opens PDFs, images, text and archives in a throwaway bubblewrap sandbox: no network, an empty home folder, and a copy of the file that's deleted afterwards. | A sandbox, not a virtual machine. Office documents need a viewer added. |
| 9 | Work/Personal Barriers | **Built** | Each space is a separate standard account, so files, app data, browser sign-ins, accounts and notifications are fully apart. Both spaces can use ~/Shared. Switching keeps both running. | Creating a space needs the administrator password. Spaces aren't admins. |
| 10 | Workspace Transfer | **Basic** | Exports a capsule and its files to one `.scouthub` file. On the other PC, the import lists anything that didn't come along and the command to install each missing app. Switch Check covers moving from Windows. | 4 GB limit per capsule. |
| 11 | Install Receipt | **Built** (Flatpak apps) | Shows each app's version, size, source and every access in plain words, most serious first. Removal can keep or delete the app's data. | System programs are part of the image, so their receipt is the image version. |
| 12 | Resource Controls | **Basic** | Memory limit, processor limit and priority for any open app. The limits end when the app closes. | No graphics or network-speed limits. |
| 13 | Source Trail | **Basic** | Shows the download address and referring page (when the browser recorded them), created and changed dates, and the number of Rewind versions. | Not every browser records where a file came from. |
| 14 | Rescue Desktop | **Basic** | Automatic rollback after failed starts (greenboot health check), the previous version kept in the boot menu, and a rescue script that copies files from any live USB, including earlier Rewind points in time. | No separate rescue partition: that changes the disk layout, so it belongs in a tested installer. |

## Also built

| Feature | Where |
|---|---|
| Signed updates | Sign the image with cosign; PCs refuse unsigned or tampered updates (README, *Signed updates*) |
| SCOUTHUB logo and wallpaper | *About this System*, app icon, first-login wallpaper |
| Command palette | Meta+Space: apps, settings, files, actions and the Assistant |

## Built from the idea bank

| Idea | Where |
|---|---|
| 1 Search files using remembered descriptions | Assistant, command palette |
| 2 Find meaningful duplicates with different names | Tools → Find duplicate files |
| 9 Preview and remove personal file metadata before sharing | Tools → Remove personal info |
| 10 Storage overview | Diagnostics → Storage |
| 12 Offline dictation across apps | Meta+H |
| 16 Explain error messages | Assistant |
| 21 Search system and app actions from one command interface | Command palette (Meta+Space) |
| 24 Show which apps affect startup speed | Diagnostics → Why is startup slow? |
| 31 Diagnose PC, router, DNS or internet | Diagnostics → Check my network |
| 34 Pause internet access for one app | Apps → Block internet |
| 54 Warn about signs of drive failure | Diagnostics → Drive health |
| 55 Preview exactly what storage cleanup will remove | Tools → Free up space |
| 57 Explain likely causes of slow startup | Diagnostics |
| 60 Save a compact system health report | Diagnostics → Save a health report |
| 62 Explain heat and ways to reduce it | Diagnostics → Heat and fans |
| 63 Explain battery health | Diagnostics → Battery health |
| 67 Warn when apps compete for memory | Diagnostics → Memory |
| 81 Show when system settings changed | Rewind timeline → Settings changed |
| 91 Find settings by describing the outcome | Assistant, command palette |
| 98 Repair-shop report with private data excluded by default | Diagnostics → Health report |
| 100 Preview what will transfer from an old computer | Switch Check |

## What still needs doing

These can't be finished by writing code alone:

- **Testing on real PCs.** The blueprint calls for a lab of 25 to 50 models. Expect fixes after the
  first tests on real hardware.
- **An independent security audit,** especially of Safe Open, Permission Leases and the space helper.
- **Accessibility testing** with screen-reader users, and **translations** of the SCOUTHUB apps.
- **Your signing key.** Signing is built in, but only you can create the key (see README).
- **A boot screen** with the SCOUTHUB logo (the boot screen is built into Fedora's start-up files).

Planned for later releases: a separate rescue partition, Safe Open in a lightweight virtual machine,
live captions, Focus exceptions per person, and restoring window positions in capsules.
