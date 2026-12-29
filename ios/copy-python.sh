#!/bin/bash
# A build step in Xcode: puts Python, its packages and the engine into the app.
set -euo pipefail
export EXPANDED_CODE_SIGN_IDENTITY="${EXPANDED_CODE_SIGN_IDENTITY:--}" # "-": signed for this computer only
export EXPANDED_CODE_SIGN_IDENTITY_NAME="${EXPANDED_CODE_SIGN_IDENTITY_NAME:-}"
root="$PROJECT_DIR/.."
app="$CODESIGNING_FOLDER_PATH"

rsync -a --delete "$PROJECT_DIR/Parts/packages$EFFECTIVE_PLATFORM_NAME/" "$app/packages/"
set +u
source "$PROJECT_DIR/Parts/Python.xcframework/build/utils.sh"
install_python Parts/Python.xcframework
install_site_packages Parts/Python.xcframework packages
set -u

# The same tested engine as on the other systems.
rm -rf "$app/app" && mkdir "$app/app"
for name in secure link files keys mqtt meet streams previews version media vault session; do
    cp "$root/$name.py" "$app/app/"
done
cp "$PROJECT_DIR/PeerBurrow/Engine/phone.py" "$PROJECT_DIR/Parts/cacert.pem" "$app/app/"

# One number for all apps.
number=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$root/version.py" | tr -d '\r')
for key in CFBundleShortVersionString CFBundleVersion; do
    plutil -replace $key -string "$number" "$TARGET_BUILD_DIR/$INFOPLIST_PATH"
done
