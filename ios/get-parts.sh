#!/bin/bash
# Downloads Python and its packages for iOS into ios/Parts, each checked against its known sha256.
# Then: xcodegen generate --spec ios/project.yml
set -euo pipefail
cd "$(dirname "$0")"
rm -rf Parts && mkdir Parts && cd Parts

get() { # address, sha256, file
    curl -fsSL --retry 3 -o "$3" "$1"
    echo "$2  $3" | shasum -a 256 -c -
}

# Python itself and cryptography come from BeeWare, the project behind Python on iOS. PyPI has no cryptography for iOS.
get https://github.com/beeware/Python-Apple-support/releases/download/3.13-b20/Python-3.13-iOS-support.b20.tar.gz \
    817b564fc4cc89be39ae1b165c8e1840efcbbfa3dfdd4e66dc2937319ce229a5 python.tar.gz
beeware=https://pypi.anaconda.org/beeware/simple/cryptography/47.0.0/cryptography-47.0.0-cp313-abi3-ios_13_0
get ${beeware}_arm64_iphoneos.whl e62eec90567173553046e20e05c8e190dd785e002cca300e01b8202788bee948 crypto-iphoneos.zip
get ${beeware}_arm64_iphonesimulator.whl 3d9650d49dfd995971d79201800e5dc46a1c0bf35391c4e7af8266efb6bf8262 crypto-iphonesimulator.zip
pypi=https://files.pythonhosted.org/packages
get $pypi/9d/f4/035513d4117049066b4779dc3b7c0c0fdad175fa13731c9f4003f1cd1478/cffi-2.1.1-cp313-cp313-ios_13_0_arm64_iphoneos.whl \
    b5bdfd1c873d4e093aabc0ca84c4ca6dbc4f752afb5c86f146d9742580c9da2e cffi-iphoneos.zip
get $pypi/76/af/2aeb4dbb5fc41a04161ae9ff1518de7cec08e164f44a8ce6a4cf7fd2cd1d/cffi-2.1.1-cp313-cp313-ios_13_0_arm64_iphonesimulator.whl \
    31348097ff5bbe827ccc41795d4dd099d9f0625e7def00ee653c137a490c2a6c cffi-iphonesimulator.zip
get $pypi/6d/39/5eec3296860b94ac20bb8ed807725b88f6adfab3f343df592afd975f5f86/certifi-2026.11.20-py3-none-any.whl \
    7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f certifi.zip

tar xzf python.tar.gz Python.xcframework
# Not needed in the app: tests, the editor and the installer of Python.
(cd Python.xcframework/lib/python3.13 && rm -rf test idlelib tkinter turtledemo ensurepip pydoc_data)
find Python.xcframework -name '_test*.so' -o -name '_ctypes_test*.so' -o -name 'xx*.so' | while read -r file; do rm "$file"; done
for system in iphoneos iphonesimulator; do
    unzip -q crypto-$system.zip 'cryptography/*' -x '*.pyi' -d packages-$system
    unzip -q cffi-$system.zip '_cffi_backend*' -d packages-$system
done
unzip -qj certifi.zip certifi/cacert.pem
rm ./*.zip python.tar.gz
