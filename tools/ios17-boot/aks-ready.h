/* aks-ready.h: when is the key store (AKS) really talking to the SEP? Shared by plusra1n-sep (step 7, its "SEP UP"
   marker) and plusra1n-keybag (its gate before any AKS call). Pure: the callers read IOKit and the kernel log and pass
   the answers in, so the rule is compiled and tested on the Mac (tests/test_sep_storage17.py).

   Why not "an AppleSEPKeyStore service": that class does not exist. The kext com.apple.driver.AppleSEPKeyStore
   publishes IOClass "AppleKeyStore" on IOResources (k17 prelink personality; same on 16.1, fullboot ioreg), and nothing
   attaches under the sep-endpoint,sks nub. S1 boot 3 (2026-12-11) waited 30 s for IOServiceMatching("AppleSEPKeyStore")
   with the SEP alive and never matched.

   What "ready" looks like (E1, plan 76 step 3c, no aks-endpoint=0): "SEP EP 18 enabled" then, 0.17 s later,
     AppleSEPKeyStore:6175:0: negotiated to ipc header theirs:v2, ours:v2 -> negotiated:v2
   On S1 (aks-endpoint=0 kept) AKS treats the SEP as not booted and never negotiates, so this rule is for S2 only.

   Ready = AppleSEPManager sep-booted = Yes, an AppleKeyStore service, the sep-endpoint,sks nub, and one whole kernel-log
   line with "AppleSEPKeyStore:", "negotiated to ipc header" and "-> negotiated:v". */
#ifndef PLUSRA1N_AKS_READY_H
#define PLUSRA1N_AKS_READY_H

#include <string.h>

#define AKS_SERVICE_CLASS "AppleKeyStore"
#define SKS_NUB "sep-endpoint,sks"

/* 1 when one line of log (lines end at '\n' or the end) carries all three parts of AKS's negotiation line. */
static int aks_negotiated(const char *log)
{
    if (!log) return 0;
    for (const char *line = log; *line; ) {
        const char *end = strchr(line, '\n');
        size_t len = end ? (size_t)(end - line) : strlen(line);
        const char *who = NULL, *what = NULL, *result = NULL;
        for (size_t i = 0; i < len; i++) {
            if (!who && len - i >= 17 && !strncmp(line + i, "AppleSEPKeyStore:", 17)) who = line + i;
            if (who && !what && len - i >= 24 && !strncmp(line + i, "negotiated to ipc header", 24)) what = line + i;
            if (what && !result && len - i >= 16 && !strncmp(line + i, "-> negotiated:v", 15)
                && line[i + 15] >= '1' && line[i + 15] <= '9') result = line + i;
        }
        if (who && what && result) return 1;
        if (!end) break;
        line = end + 1;
    }
    return 0;
}

/* NULL when AKS is ready, else why not (for the log). */
static const char *aks_ready_refusal(int sep_booted, int keystore_service, int sks_nub, const char *kernel_log)
{
    if (!sep_booted) return "AppleSEPManager does not report sep-booted = Yes";
    if (!keystore_service) return "no " AKS_SERVICE_CLASS " service (com.apple.driver.AppleSEPKeyStore) in the registry";
    if (!sks_nub) return "no " SKS_NUB " nub (the SEP has not published the key-store endpoint)";
    if (!aks_negotiated(kernel_log)) return "AppleSEPKeyStore has not logged its SEP IPC negotiation (-> negotiated:v)";
    return NULL;
}

#endif
