### AnyKernel3 Ramdisk Mod Script
## osm0sis @ xda-developers
## Unbolt Mainpipe build: __DEVICE__ / __FIRMWARE__ / __MANAGER_LABEL__

### AnyKernel setup
# global properties
properties() { '
kernel.string=__KERNEL_STRING__
do.devicecheck=1
do.modules=0
do.systemless=0
do.cleanup=1
do.cleanuponabort=0
do.check_boot_version=0
device.name1=__DEVICE_CODENAME__
device.name2=
device.name3=
device.name4=
device.name5=
supported.versions=__ANDROID_VERSION__
supported.patchlevels=
supported.vendorpatchlevels=
keycheck.timeout=10
'; } # end properties


### AnyKernel install
## boot shell variables
block=boot
is_slot_device=auto
ramdisk_compression=auto
patch_vbmeta_flag=auto
no_magisk_check=1

# import functions/variables and setup patching - see for reference (DO NOT REMOVE)
. tools/ak3-core.sh

# Firmware guard: only flash on the exact firmware this Mainpipe build was compiled for.
__FIRMWARE_GUARD__

# GKI check
kernel_version=$(cat /proc/version | awk -F '-' '{print $1}' | awk '{print $3}')
case $kernel_version in
    5.10*) gki_supported=true ;;
    5.15*) gki_supported=true ;;
    6.1*) gki_supported=true ;;
    6.6*) gki_supported=true ;;
    6.12*) gki_supported=true ;;
    *) gki_supported=false ;;
esac

ui_print " "
ui_print "Unbolt Mainpipe build"
ui_print "Device: __DEVICE__ (__DEVICE_CODENAME__)  Firmware: __FIRMWARE__"
ui_print "Manager: __MANAGER_LABEL__  Kernel: __KERNEL_LABEL__"
ui_print "Selected extras: __EXTRAS_SUMMARY__"
__CREDIT_LINES__
ui_print "AnyKernel3: osm0sis @ xda-developers (BSD-licensed AK3 scripts)"
ui_print " "
$gki_supported || abort "  -> Non-GKI device, abort."

# pre-flash backup of the working boot image (slot-aware, generic for every Samsung device)
bk_slot=$(getprop ro.boot.slot_suffix 2>/dev/null)
bk_dev="/dev/block/by-name/boot${bk_slot}"
[ -e "$bk_dev" ] || bk_dev="/dev/block/by-name/boot"
bk_dir="/sdcard/Download/unbolt-backup"
mkdir -p "$bk_dir" 2>/dev/null
ui_print "Backing up current boot to $bk_dir/boot-preflash.img"
if ! dd if="$bk_dev" of="$bk_dir/boot-preflash.img" bs=1048576 2>/dev/null; then
  abort "Could not back up the current boot image ($bk_dev) - nothing was flashed."
fi

# boot install
split_boot

if [ -f "$SPLITIMG/ramdisk.cpio" ]; then
    unpack_ramdisk
    write_boot
else
    flash_boot
fi

__RECOVERY_BLOCK__

__MODULES_BLOCK__
