# shellcheck shell=bash
# Shared by the image and kernel scripts. Use one private tree for each attempt,
# including partial output. Never clean the caller's --work or --output directory.

# Renaming an archive or importing a rootfs leaves the production payload intact.
# Match the older EDK2 bytes from the two v1.0.1 templates, not a filename.
older_card_firmware() {
    local dir=$1 digest
    [ -f "$dir/partition_flash.json" ] && [ -f "$dir/edk2.itb" ] || return 0
    digest=$(sha256sum < "$dir/edk2.itb") || return 1
    case "${digest%% *}" in
        30160d45001268913f34ecc1b30c4d42ee35ca032da193dd2c4eede179490853) printf 'K1\n' ;;
        20fc4b69f2df8a0d6c897974814086b86bf4aeb7a47bc0e1360903ac48d9173c) printf 'K3\n' ;;
    esac
}

begin_run() {
    : "${work:?}" "${script_dir:?}" "${output:?}"
    run_kind=$1
    shift
    job=$(mktemp -d "$work/run-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX") || die "Cannot create a run in $work."
    exec {job_lock}< "$job" || die "Cannot open $job."
    flock -n "$job_lock" || die "Cannot lock $job."
    run_tool="$script_dir/lib/build_run.py"
    python3 -I "$run_tool" start "$job" "$run_kind" "$output" "$@" || die "Cannot record build inputs."
    # Both callers use run_dir for the private build files.
    # shellcheck disable=SC2034
    run_dir="$job/scratch"
    trap report_failure EXIT
    trap 'exit 130' INT TERM HUP
    info "工作目录 / Build directory: $job"
}

report_failure() {
    [ -f "$job/run.json" ] || return 0
    # A failed sudo build should leave its diagnostics readable by the caller.
    local log
    for log in "$job"/*.log; do
        [ ! -f "$log" ] || [ -L "$log" ] || chmod 0640 "$log"
    done
    printf '日志 / Logs: %s\n' "$job" >&2
    printf '清理临时文件，保留日志 / Clean temporary files only:\n  ./builder clean %q\n' "$job" >&2
    if [ "$run_kind" != direct ]; then
        printf '或修正输入后清理并重试 / Or fix the inputs, clean and rebuild:\n  ./builder retry %q\n' "$job" >&2
    fi
}

# Without /proc/self/fd, apt in a chroot can try fcntl on every descriptor
# up to Docker's limit (over a billion on some hosts). Only cap the child.
chroot_run() (
    local limit
    limit=$(ulimit -Sn) || return 1
    if [[ "$limit" == unlimited || "$limit" -gt 4096 ]]; then
        ulimit -Sn 4096 || return 1
    fi
    chroot "${root:?image root required}" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 \
        DEBIAN_FRONTEND=noninteractive "$@"
)

collect_kernel_packages() {
    local source=$1 destination=$2 cross_build=$3
    local files=(-name '*.deb' -o -name '*.buildinfo' -o -name '*.changes')
    if (( cross_build )); then
        # The meta target also emits linux-headers-<flavour> without the
        # versioned headers it depends on. Keep only the boot set for users.
        files=('(' -name 'linux-image-*.deb' -o -name 'linux-base-*.deb' ')' ! -name '*-dbg_*.deb')
    fi
    find "$source" -maxdepth 1 -type f \( "${files[@]}" \) -exec mv -t "$destination" -- {} +
}

finish_run() {
    python3 -I "$run_tool" publish "$job" "$output" "$1" || die "Cannot save the complete build."
    remove_completed_run
}

remove_completed_run() {
    trap - EXIT
    python3 -I "$run_tool" finish "$job" "${keep_tree:-0}" ||
        printf 'Build complete. Check temporary files at %s\n' "$job" >&2
}
