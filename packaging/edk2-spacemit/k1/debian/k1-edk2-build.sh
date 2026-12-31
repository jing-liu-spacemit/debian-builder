#!/bin/sh
# Run the edk2 build with a bounded retry for one specific, reproducible
# defect in edk2's generated makefiles.
#
# The defect: every module's generated GNUmakefile makes
#   <build>/FV/Ffs/<GUID><Name>/<Name>.offset
# depend on
#   <build>/.../<Name>/DEBUG/<Name>.efi
# but DEBUG/<Name>.efi is not a target: it is a side effect of the
# OUTPUT/<Name>.efi rule (GenFw writes OUTPUT/, then `cp` to DEBUG/).  On a
# cold Build/ tree make therefore reports "No rule to make target ... DEBUG/
# <Name>.efi" and aborts the whole build, even though nothing is wrong with the
# source.  Once the file exists, the next round proceeds and the build makes
# incremental progress, so it converges.
#
# What this wrapper does NOT do: it does not retry anything else.  A round is
# retried only if every "No rule to make target" line in it is exactly the
# DEBUG/<Name>.efi -> FV/Ffs/<GUID>/<Name>.offset dependency above AND there is
# no compiler-level error.  Any other outcome exits 1 immediately.
#
# Usage: k1-edk2-build.sh LOGDIR CMD [ARG...]
#
# Each round writes its own log (round-01.log, round-02.log, ...) so an earlier
# error is never overwritten.

set -u

MAX_ROUNDS=${K1_EDK2_MAX_ROUNDS:-20}

if [ "$#" -lt 2 ]; then
    echo "usage: $0 LOGDIR CMD [ARG...]" >&2
    exit 2
fi

logdir=$1
shift

mkdir -p "$logdir" || exit 1

# GNU make's own wording, anchored at both ends:
#   make: *** No rule to make target '<...>/DEBUG/<Name>.efi', needed by
#             '<...>/FV/Ffs/<GUID><Name>/<Name>.offset'.  Stop.
#   make[2]: *** ... (same body)
# Both paths must be inside the build tree and must agree on <Name>.
TARGET_RE="^make(\[[0-9]+\])?: \\*\\*\\* No rule to make target '[^']*/DEBUG/([^/']+)\\.efi', needed by '[^']*/FV/Ffs/[^']+/\\2\\.offset'\\.  Stop\\.\$"

round=0
while [ "$round" -lt "$MAX_ROUNDS" ]; do
    round=$((round + 1))
    log=$(printf '%s/round-%02d.log' "$logdir" "$round")

    if "$@" >"$log" 2>&1; then
        echo "edk2 build succeeded on round $round (log: $log)"
        exit 0
    else
        rc=$?
    fi

    total_norule=$(grep -c "No rule to make target" "$log" 2>/dev/null || true)
    known_norule=$(grep -cE "$TARGET_RE" "$log" 2>/dev/null || true)
    total_norule=${total_norule:-0}
    known_norule=${known_norule:-0}

    if [ "$total_norule" -eq 0 ] || [ "$known_norule" -ne "$total_norule" ]; then
        echo "edk2 build failed (exit $rc) for a reason other than the known DEBUG/*.efi race; not retrying." >&2
        echo "round log: $log" >&2
        grep -E "No rule to make target|: error|: fatal error|Error [0-9]+" "$log" | tail -20 >&2
        exit 1
    fi

    if grep -Eq "(^|[^A-Za-z_])(fatal error|[^:]*\.(c|h|cc|cpp|S|s|asm):[0-9]+:[0-9]+: error)" "$log"; then
        echo "edk2 build failed (exit $rc) with a compiler error, alongside the known race; not retrying." >&2
        echo "round log: $log" >&2
        grep -E "fatal error|: error" "$log" | tail -20 >&2
        exit 1
    fi

    echo "edk2 known DEBUG/*.efi race on round $round ($known_norule line(s)); retrying"
done

echo "edk2 build did not converge in $MAX_ROUNDS rounds; last log: $(printf '%s/round-%02d.log' "$logdir" "$round")" >&2
exit 1
