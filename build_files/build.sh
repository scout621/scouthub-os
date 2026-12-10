#!/bin/bash
# Runs inside the image build. Installs SCOUTHUB's packages, branding and services.
set -euo pipefail

echo "== SCOUTHUB OS ${SCOUTHUB_VERSION:-1.0} on Fedora ${FEDORA_VERSION:-45} =="

# --- Packages -------------------------------------------------------------
# Required: the SCOUTHUB apps and features depend on these.
REQUIRED=(
  python3-gobject gtk4 libadwaita     # SCOUTHUB Home and the command palette
  bubblewrap                          # Safe Open sandbox
  btrfs-progs                         # Rewind snapshots
  libnotify                           # notifications (notify-send)
  poppler-utils                       # PDF text for the Assistant's file search
  okular gwenview kwrite ark          # viewers used by Safe Open
  wireplumber pipewire-utils          # volume actions (wpctl) and dictation recording (pw-record)
  wl-clipboard                        # dictation: copy text for pasting
  udisks2                             # drive health
)
# Optional: installed when the Fedora release provides them.
OPTIONAL=(
  greenboot greenboot-default-health-checks   # automatic rollback after failed boots
  mat2                                        # remove personal info from files
  llama-cpp                                   # optional local language model engine
  python3-pywhispercpp                        # offline dictation (whisper.cpp)
)

if command -v dnf >/dev/null 2>&1; then
  install() { dnf -y install "$@"; }
else
  install() { rpm-ostree install -y "$@"; }
fi
install "${REQUIRED[@]}"
for pkg in "${OPTIONAL[@]}"; do
  install "$pkg" || echo "Optional package not available in this Fedora release: $pkg"
done
command -v dnf >/dev/null 2>&1 && dnf clean all || true

# --- Branding ---------------------------------------------------------------
# ID stays "fedora" so Fedora's update and package tools keep working.
OSR=/usr/lib/os-release
sed -i \
  -e "s/^NAME=.*/NAME=\"SCOUTHUB OS\"/" \
  -e "s/^PRETTY_NAME=.*/PRETTY_NAME=\"SCOUTHUB OS ${SCOUTHUB_VERSION:-1.0} (based on Fedora Kinoite ${FEDORA_VERSION:-45})\"/" \
  -e "s/^VARIANT=.*/VARIANT=\"SCOUTHUB\"/" \
  -e "s/^VARIANT_ID=.*/VARIANT_ID=scouthub/" \
  -e "s|^HOME_URL=.*|HOME_URL=\"https://github.com/scouthub-os\"|" \
  "$OSR"
grep -q '^VARIANT_ID=' "$OSR" || echo 'VARIANT_ID=scouthub' >> "$OSR"
sed -i 's/^LOGO=.*/LOGO=scouthub-logo/' "$OSR"
grep -q '^LOGO=' "$OSR" || echo 'LOGO=scouthub-logo' >> "$OSR"
gtk-update-icon-cache -f -t /usr/share/icons/hicolor 2>/dev/null || true
grep -q '^IMAGE_VERSION=' "$OSR" || echo "IMAGE_VERSION=${SCOUTHUB_VERSION:-1.0}" >> "$OSR"

# Boot menu name
if [ -f /usr/lib/bootupd/grub2-static/grub-static-pre.cfg ]; then
  sed -i 's/Fedora Linux/SCOUTHUB OS/g' /usr/lib/bootupd/grub2-static/grub-static-pre.cfg || true
fi

# --- Signed updates (when the builder provides a public key) -------------------
# Put your cosign public key in build_files/cosign.pub and build with
# --build-arg IMAGE_REF=ghcr.io/<you>/scouthub-os . PCs then refuse updates that
# aren't signed with your private key.
if [ -f /tmp/build_files/cosign.pub ] && [ -n "${IMAGE_REF:-}" ]; then
  install -D -m 0644 /tmp/build_files/cosign.pub /etc/pki/containers/scouthub.pub
  mkdir -p /etc/containers/registries.d
  REGISTRY_HOST="${IMAGE_REF%%/*}"
  printf 'docker:\n  %s:\n    use-sigstore-attachments: true\n' "$REGISTRY_HOST" \
    > /etc/containers/registries.d/scouthub.yaml
  python3 - "$IMAGE_REF" <<'PYEOF'
import json, sys
ref = sys.argv[1]
path = "/etc/containers/policy.json"
try:
    policy = json.load(open(path))
except (OSError, ValueError):
    policy = {"default": [{"type": "insecureAcceptAnything"}], "transports": {}}
policy.setdefault("transports", {}).setdefault("docker", {})[ref] = [{
    "type": "sigstoreSigned", "keyPath": "/etc/pki/containers/scouthub.pub",
    "signedIdentity": {"type": "matchRepository"}}]
json.dump(policy, open(path, "w"), indent=2)
PYEOF
  echo "Signed updates required for $IMAGE_REF"
fi

# --- Permissions on SCOUTHUB files -------------------------------------------
chmod 0755 /usr/bin/scouthub /usr/libexec/scouthub/* /etc/greenboot/check/required.d/*.sh
python3 -m compileall -q /usr/lib/scouthub

# --- Updates: stage system updates automatically (applied at next restart) ---
if [ -f /etc/rpm-ostreed.conf ]; then
  sed -i 's/^#\?AutomaticUpdatePolicy=.*/AutomaticUpdatePolicy=stage/' /etc/rpm-ostreed.conf
fi

# --- Services ---------------------------------------------------------------
systemctl enable scouthub-rewind.timer
systemctl enable scouthub-flathub.service
systemctl enable rpm-ostreed-automatic.timer || true
systemctl --global enable scouthub-leases.timer
systemctl --global enable scouthub-llm-idle.timer

# Greenboot unit names differ between versions: enable whichever exist.
for unit in greenboot-healthcheck.service greenboot-task-runner.service \
            greenboot-grub2-set-counter.service greenboot-grub2-set-success.service \
            greenboot-rpm-ostree-grub2-check-fallback.service greenboot-status.service \
            greenboot-set-rollback-trigger.service redboot-auto-reboot.service redboot-task-runner.service; do
  if [ -e "/usr/lib/systemd/system/$unit" ]; then
    systemctl enable "$unit" || true
  fi
done

echo "== SCOUTHUB build step finished =="
