#!/bin/sh
set -eu
project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ "$project_dir" != "$HOME/Custom Controller" ]; then
    echo 'Install this project at ~/Custom Controller first.' >&2
    exit 1
fi
mkdir -p "$HOME/.config/systemd/user"
unit_path="$HOME/.config/systemd/user/custom-controller.service"
if [ -e "$unit_path" ] && ! cmp -s "$project_dir/deploy/custom-controller.service" "$unit_path"; then
    echo 'An existing different service file was found; inspect it before replacing.' >&2
    exit 1
fi
cp "$project_dir/deploy/custom-controller.service" "$unit_path"
systemctl --user daemon-reload
systemctl --user enable --now custom-controller.service
systemctl --user --no-pager status custom-controller.service
