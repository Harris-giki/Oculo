# Source this to build the firmware:   . livekit/scripts/idf_env.sh
# Works like ESP-IDF's export.sh but only needs the ESP32-S3 (Xtensa) toolchain,
# so the 2 GB RISC-V toolchain doesn't have to be installed.
export IDF_PATH="${IDF_PATH:-$HOME/esp/esp-idf}"
export IDF_PYTHON_ENV_PATH="${IDF_PYTHON_ENV_PATH:-$(ls -d "$HOME"/.espressif/python_env/idf5.5_py3.1[0-3]_env 2>/dev/null | tail -1)}"
_xt=$(ls -d "$HOME"/.espressif/tools/xtensa-esp-elf/*/xtensa-esp-elf/bin | tail -1)
export ESP_ROM_ELF_DIR="$(ls -d "$HOME"/.espressif/tools/esp-rom-elfs/* | tail -1)/"
export PATH="$IDF_PYTHON_ENV_PATH/bin:$_xt:$IDF_PATH/tools:$PATH"
unset _xt
idf.py --version
