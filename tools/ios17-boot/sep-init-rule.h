/*
 * sep-init-rule.h: when plusra1n-sep may go on to `seputil --load` after init_data_protection (77-sep-storage-plan.md,
 * seputil-order lane). Pure C (string.h only) so the Mac unit tests run it on the exact text the phone printed.
 *
 * init_data_protection hands the kernel the gigalocker path, then tries to load the sepOS from Preboot itself. Preboot is
 * not mounted on the storage boot, so that load must fail: only then is our one --load the first and only load.
 * Accepted only when ALL hold:
 *   - exit status 5 (0 = it loaded a sepOS by itself);
 *   - "Gigalocker file (<RAM gigalocker>) exists" and "Gigalocker initialization completed";
 *   - its own Preboot load failed in one of the two known ways:
 *       a) "while retrieving path for personalized data" (predicted statically, lane F1), or
 *       b) "init_data_protection: can't open '/private/preboot/<HEX>/usr/standalone/firmware/sep-firmware.img4',
 *          errno: No such file or directory(2)" (what the phone printed on the S1 boot of 2026-12-11), HEX = upper-case
 *          hex digits only, ENOENT only;
 *   - none of the lines that mean the SEP or the gigalocker are in another state.
 * The caller also requires AppleSEPManager sep-booted = No afterwards.
 */
#ifndef PLUSRA1N_SEP_INIT_RULE_H
#define PLUSRA1N_SEP_INIT_RULE_H

#include <string.h>

#define SEP_INIT_PREBOOT_OPEN "init_data_protection: can't open '/private/preboot/"
#define SEP_INIT_PREBOOT_TAIL "/usr/standalone/firmware/sep-firmware.img4', errno: No such file or directory(2)"

static const char *const SEP_INIT_FORBIDDEN[] = {
    "xART is not supported", "Failed to initialize gigalocker", "preloaded", "Skipping SEP firmware load",
    "Timeout trying to connect", "Failed to connect", NULL};

/* 1 if text holds the exact Preboot open failure line (b) with an upper-case hex directory name. */
static int sep_init_preboot_enoent(const char *text)
{
    for (const char *at = strstr(text, SEP_INIT_PREBOOT_OPEN); at; at = strstr(at + 1, SEP_INIT_PREBOOT_OPEN)) {
        if (at != text && at[-1] != '\n') continue;                       /* must start a line */
        const char *p = at + strlen(SEP_INIT_PREBOOT_OPEN), *hex = p;
        while ((*p >= '0' && *p <= '9') || (*p >= 'A' && *p <= 'F')) p++;
        if (p - hex < 16 || p - hex > 128) continue;
        size_t tail = strlen(SEP_INIT_PREBOOT_TAIL);
        if (strncmp(p, SEP_INIT_PREBOOT_TAIL, tail) != 0) continue;
        if (p[tail] != '\0' && p[tail] != '\n' && p[tail] != '\r') continue;   /* must end the line */
        return 1;
    }
    return 0;
}

/* NULL = go on to seputil --load; otherwise the reason to stop. gl_exists = the exact "Gigalocker file (...) exists"
   text for the RAM copy. */
static const char *sep_init_refusal(int rc, const char *out, const char *gl_exists)
{
    if (rc != 5) return "init_data_protection did not exit 5 (0 = it loaded a sepOS itself); seputil --load not run";
    for (int i = 0; SEP_INIT_FORBIDDEN[i]; i++)
        if (strstr(out, SEP_INIT_FORBIDDEN[i]))
            return "init_data_protection printed a line that means another SEP/gigalocker state; seputil --load not run";
    if (!strstr(out, gl_exists) || !strstr(out, "Gigalocker initialization completed"))
        return "init_data_protection did not report the RAM gigalocker initialised; seputil --load not run";
    if (!strstr(out, "while retrieving path for personalized data") && !sep_init_preboot_enoent(out))
        return "init_data_protection did not report its own Preboot load failing (lookup or ENOENT); seputil --load not run";
    return NULL;
}

#endif /* PLUSRA1N_SEP_INIT_RULE_H */
