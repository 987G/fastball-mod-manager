/* Music+ start-point helper: where a walk-up song should start (the part the crowd knows).
 *
 *   musicplus-helper.exe tags  <file>                    -> {"title", "artist", "duration"}
 *   musicplus-helper.exe start <file> <title> <artist>   -> {"seconds", "method": "preview"|"guess", "confidence"}
 *   musicplus-helper.exe align <full-file> <preview-file> -> the same as start, with a local file as the preview
 *
 * start fetches the song's 30 s store preview (iTunes Search API, the only network use), decodes it in memory and
 * finds it inside the full file: onset-envelope correlation gives a few candidate lags, raw-sample correlation
 * refines them and its normalised value is the confidence. Below 0.5 (or with no preview, no network, or no AAC
 * decoder as on Windows N editions) the start is the first point where the song gets loud and stays loud. Every
 * start is moved back so at least 20 s play. A port of mods/walkup-music/tools/starts.py (same rate, windows,
 * thresholds and title / artist matching), with Media Foundation in place of ffmpeg and numpy.
 *
 * Output is one JSON object on stdout in UTF-8; on failure {"error": "<one sentence>"} and exit code 1.
 * MIT licence, like the rest of the Show Mod Manager.
 */
#define COBJMACROS
#define _WIN32_WINNT 0x0A00
#define WINVER 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <initguid.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <mferror.h>
#include <propsys.h>
#include <propvarutil.h>
#include <propkey.h>
#include <shlwapi.h>
#include <shobjidl.h>
#include <winhttp.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>

#define SR 11025                 /* analysis rate (starts.py SR) */
#define MIN_PLAY 20.0            /* seconds that must play after the start point */
#define PREVIEW_MIN_CONF 0.5     /* raw-sample similarity needed to trust a preview alignment */
#define USER_AGENT L"music-plus/1.0"
#define NET_TIMEOUT_MS 30000
#define MAX_DOWNLOAD (32u << 20)
#define NFFT 512
#define HOP 256
#define BANDS 8

/* In mfplat since Windows 7; llvm-mingw's mfidl.h leaves it out. */
STDAPI MFCreateMFByteStreamOnStream(IStream *stream, IMFByteStream **byte_stream);

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* ------------------------------------------------------------------ small helpers */

typedef struct { char *p; size_t n, cap; } Buf;

static void buf_add(Buf *b, const void *s, size_t n) {
    if (b->n + n + 1 > b->cap) {
        size_t cap = b->cap ? b->cap : 256;
        while (cap < b->n + n + 1) cap *= 2;
        char *p = realloc(b->p, cap);
        if (!p) { ExitProcess(2); }
        b->p = p; b->cap = cap;
    }
    memcpy(b->p + b->n, s, n);
    b->n += n;
    b->p[b->n] = 0;
}
static void buf_str(Buf *b, const char *s) { buf_add(b, s, strlen(s)); }
static void buf_fmt(Buf *b, const char *fmt, ...) {
    char tmp[256];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(tmp, sizeof tmp, fmt, ap);
    va_end(ap);
    if (n > 0) buf_add(b, tmp, (size_t)n < sizeof tmp ? (size_t)n : sizeof tmp - 1);
}

static char *w2u(const wchar_t *w) {
    int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, NULL, 0, NULL, NULL);
    char *s = malloc(n > 0 ? n : 1);
    if (n <= 0) { s[0] = 0; return s; }
    WideCharToMultiByte(CP_UTF8, 0, w, -1, s, n, NULL, NULL);
    return s;
}
static wchar_t *u2w(const char *s) {
    int n = MultiByteToWideChar(CP_UTF8, 0, s, -1, NULL, 0);
    wchar_t *w = malloc(sizeof(wchar_t) * (n > 0 ? n : 1));
    if (n <= 0) { w[0] = 0; return w; }
    MultiByteToWideChar(CP_UTF8, 0, s, -1, w, n);
    return w;
}

static void json_str(Buf *b, const char *s) {   /* s is UTF-8; NULL -> null */
    if (!s) { buf_str(b, "null"); return; }
    buf_str(b, "\"");
    for (; *s; s++) {
        unsigned char c = (unsigned char)*s;
        if (c == '"') buf_str(b, "\\\"");
        else if (c == '\\') buf_str(b, "\\\\");
        else if (c == '\n') buf_str(b, "\\n");
        else if (c == '\r') buf_str(b, "\\r");
        else if (c == '\t') buf_str(b, "\\t");
        else if (c < 0x20) buf_fmt(b, "\\u%04x", c);
        else buf_add(b, s, 1);
    }
    buf_str(b, "\"");
}

static void json_num(Buf *b, double v, int decimals) {   /* like Python's float repr of a rounded value */
    char tmp[64];
    snprintf(tmp, sizeof tmp, "%.*f", decimals, v);
    char *dot = strchr(tmp, '.');
    if (dot) {
        char *e = tmp + strlen(tmp) - 1;
        while (e > dot + 1 && *e == '0') *e-- = 0;
    }
    buf_str(b, tmp);
}

static void out_write(const Buf *b) {
    HANDLE h = GetStdHandle(STD_OUTPUT_HANDLE);
    DWORD w;
    if (h && h != INVALID_HANDLE_VALUE) {
        WriteFile(h, b->p, (DWORD)b->n, &w, NULL);
        WriteFile(h, "\n", 1, &w, NULL);
    }
}

static int fail(const char *sentence) {
    Buf b = {0};
    buf_str(&b, "{\"error\": ");
    json_str(&b, sentence);
    buf_str(&b, "}");
    out_write(&b);
    return 1;
}

static double round_to(double v, int places) {
    double f = pow(10.0, places);
    return nearbyint(v * f) / f;   /* round half to even, like Python's round() */
}

/* ------------------------------------------------------------------ FFT (radix 2, in place) */

static void fft(double *re, double *im, size_t n, int inverse) {
    for (size_t i = 1, j = 0; i < n; i++) {
        size_t bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) {
            double t = re[i]; re[i] = re[j]; re[j] = t;
            t = im[i]; im[i] = im[j]; im[j] = t;
        }
    }
    double *cs = malloc(sizeof(double) * (n / 2 + 1)), *sn = malloc(sizeof(double) * (n / 2 + 1));
    for (size_t k = 0; k < n / 2; k++) {
        cs[k] = cos(2 * M_PI * (double)k / (double)n);
        sn[k] = (inverse ? 1 : -1) * sin(2 * M_PI * (double)k / (double)n);
    }
    for (size_t len = 2; len <= n; len <<= 1) {
        size_t half = len / 2, step = n / len;
        for (size_t i = 0; i < n; i += len) {
            for (size_t k = 0; k < half; k++) {
                double wr = cs[k * step], wi = sn[k * step];
                size_t a = i + k, b = a + half;
                double xr = re[b] * wr - im[b] * wi, xi = re[b] * wi + im[b] * wr;
                re[b] = re[a] - xr; im[b] = im[a] - xi;
                re[a] += xr; im[a] += xi;
            }
        }
    }
    free(cs); free(sn);
}

static size_t pow2_at_least(size_t n) { size_t p = 1; while (p < n) p <<= 1; return p; }

/* out[lag] = sum_i b[i] * a[lag + i] for lag = 0 .. na - nb (starts.py _xcorr). */
static double *xcorr(const double *a, size_t na, const double *b, size_t nb) {
    size_t n = pow2_at_least(na + nb);
    double *ar = calloc(n, sizeof(double)), *ai = calloc(n, sizeof(double));
    double *br = calloc(n, sizeof(double)), *bi = calloc(n, sizeof(double));
    if (!ar || !ai || !br || !bi) ExitProcess(2);
    memcpy(ar, a, na * sizeof(double));
    memcpy(br, b, nb * sizeof(double));
    fft(ar, ai, n, 0);
    fft(br, bi, n, 0);
    for (size_t k = 0; k < n; k++) {   /* A * conj(B) */
        double r = ar[k] * br[k] + ai[k] * bi[k], i = ai[k] * br[k] - ar[k] * bi[k];
        ar[k] = r; ai[k] = i;
    }
    fft(ar, ai, n, 1);
    size_t m = na - nb + 1;
    double *out = malloc(m * sizeof(double));
    for (size_t k = 0; k < m; k++) out[k] = ar[k] / (double)n;
    free(ar); free(ai); free(br); free(bi);
    return out;
}

/* Windowed sums over windows of n: s1, s2 and the population std (len(a) - n + 1 values). */
static void windowed(const double *a, size_t len, size_t n, double *sd, double *s1, double *s2) {
    double *c1 = malloc((len + 1) * sizeof(double)), *c2 = malloc((len + 1) * sizeof(double));
    c1[0] = c2[0] = 0;
    for (size_t i = 0; i < len; i++) { c1[i + 1] = c1[i] + a[i]; c2[i + 1] = c2[i] + a[i] * a[i]; }
    for (size_t i = 0; i + n <= len; i++) {
        double x1 = c1[i + n] - c1[i], x2 = c2[i + n] - c2[i];
        if (s1) s1[i] = x1;
        if (s2) s2[i] = x2;
        if (sd) { double v = x2 / n - (x1 / n) * (x1 / n); sd[i] = sqrt(v > 0 ? v : 0); }
    }
    free(c1); free(c2);
}

/* ------------------------------------------------------------------ alignment (starts.py) */

/* Per-band onset strength, band-major: out[b * frames + t]. */
static double *onsets(const float *x, size_t len, size_t *frames_out) {
    *frames_out = 0;
    if (len < NFFT) return NULL;
    size_t frames = (len - NFFT) / HOP + 1;
    double *bands = calloc(frames * BANDS, sizeof(double)), *out = calloc(frames * BANDS, sizeof(double));
    double win[NFFT], re[NFFT], im[NFFT], edges[BANDS + 1];
    for (int i = 0; i < NFFT; i++) win[i] = 0.5 - 0.5 * cos(2 * M_PI * i / (NFFT - 1));   /* np.hanning */
    double top = 5000.0 < SR / 2.0 - 1 ? 5000.0 : SR / 2.0 - 1;
    for (int i = 0; i <= BANDS; i++) edges[i] = 100.0 * pow(top / 100.0, (double)i / BANDS);   /* np.geomspace */
    edges[0] = 100.0; edges[BANDS] = top;
    int band_of[NFFT / 2 + 1];
    for (int k = 0; k <= NFFT / 2; k++) {
        double f = (double)k * SR / NFFT;
        band_of[k] = -1;
        for (int b = 0; b < BANDS; b++) if (f >= edges[b] && f < edges[b + 1]) { band_of[k] = b; break; }
    }
    for (size_t t = 0; t < frames; t++) {
        const float *fr = x + t * HOP;
        for (int i = 0; i < NFFT; i++) { re[i] = (double)(float)(fr[i] * (float)win[i]); im[i] = 0; }
        fft(re, im, NFFT, 0);
        for (int k = 0; k <= NFFT / 2; k++)
            if (band_of[k] >= 0) bands[band_of[k] * frames + t] += re[k] * re[k] + im[k] * im[k];
    }
    for (int b = 0; b < BANDS; b++) {
        double *e = bands + b * frames;
        for (size_t t = 0; t < frames; t++) e[t] = log1p(1e4 * e[t]);
        for (size_t t = 0; t < frames; t++) {
            double d = t ? e[t] - e[t - 1] : 0.0;
            out[b * frames + t] = d > 0 ? d : 0.0;
        }
    }
    free(bands);
    *frames_out = frames;
    return out;
}

static const double *g_sort_r;
static int by_r_desc(const void *a, const void *b) {
    double x = g_sort_r[*(const size_t *)a], y = g_sort_r[*(const size_t *)b];
    return x < y ? 1 : x > y ? -1 : 0;
}

/* Best k frame lags by mean per-band Pearson correlation of onset envelopes; returns how many. */
static int envelope_lags(const float *full, size_t nf, const float *pv, size_t np_, size_t *lags, int k) {
    size_t lf, n;
    double *F = onsets(full, nf, &lf), *P = onsets(pv, np_, &n);
    int found = 0;
    if (!F || !P || n < 8 || lf < n) { free(F); free(P); return 0; }
    size_t L = lf - n + 1;
    double *r = calloc(L, sizeof(double)), *sf = malloc(L * sizeof(double)), *p = malloc(n * sizeof(double));
    int used = 0;
    for (int b = 0; b < BANDS; b++) {
        const double *Pb = P + b * n, *Fb = F + b * lf;
        double mean = 0, var = 0;
        for (size_t i = 0; i < n; i++) mean += Pb[i];
        mean /= n;
        for (size_t i = 0; i < n; i++) { p[i] = Pb[i] - mean; var += p[i] * p[i]; }
        double sp = sqrt(var / n);
        if (sp <= 1e-9) continue;
        windowed(Fb, lf, n, sf, NULL, NULL);
        double *num = xcorr(Fb, lf, p, n);
        for (size_t i = 0; i < L; i++)
            if (sf[i] > 1e-9) r[i] += num[i] / (n * sp * sf[i]);
        free(num);
        used++;
    }
    if (used) {
        for (size_t i = 0; i < L; i++) r[i] /= used;
        size_t *order = malloc(L * sizeof(size_t));
        for (size_t i = 0; i < L; i++) order[i] = i;
        g_sort_r = r;
        qsort(order, L, sizeof(size_t), by_r_desc);
        size_t sep = SR / HOP > 1 ? SR / HOP : 1;   /* candidates at least 1 s apart */
        for (size_t o = 0; o < L && found < k; o++) {
            size_t i = order[o];
            int ok = 1;
            for (int j = 0; j < found; j++) {
                size_t d = i > lags[j] ? i - lags[j] : lags[j] - i;
                if (d < sep) { ok = 0; break; }
            }
            if (ok) lags[found++] = i;
        }
        free(order);
    }
    free(r); free(sf); free(p); free(F); free(P);
    return found;
}

/* Best sample offset near s0 by normalised raw-sample correlation (starts.py _refine). */
static size_t refine(const float *full, size_t nf, const double *p, size_t np_, double norm_p, size_t s0,
                     size_t w, double *cos_out) {
    size_t lo = s0 > w ? s0 - w : 0;
    size_t hi = s0 + w + np_ < nf ? s0 + w + np_ : nf;
    *cos_out = 0.0;
    if (hi <= lo || hi - lo < np_) return lo;
    size_t len = hi - lo, m = len - np_ + 1;
    double *seg = malloc(len * sizeof(double)), *s1 = malloc(m * sizeof(double)), *s2 = malloc(m * sizeof(double));
    for (size_t i = 0; i < len; i++) seg[i] = full[lo + i];
    double *num = xcorr(seg, len, p, np_);
    windowed(seg, len, np_, NULL, s1, s2);
    size_t best = 0;
    double bc = -INFINITY;
    for (size_t i = 0; i < m; i++) {
        double v = s2[i] - s1[i] * s1[i] / np_;
        double c = num[i] / (norm_p * sqrt(v > 1e-12 ? v : 1e-12));
        if (c > bc) { bc = c; best = i; }
    }
    free(seg); free(s1); free(s2); free(num);
    *cos_out = bc;
    return lo + best;
}

/* Where the preview sits in the full song: offset seconds, confidence 0..1 (starts.py align). */
static double align(const float *full, size_t nf, const float *pv, size_t np_, double *conf) {
    *conf = 0.0;
    if (np_ == 0 || nf < np_) return 0.0;
    double mean = 0, norm = 0;
    for (size_t i = 0; i < np_; i++) mean += pv[i];
    mean /= np_;
    double *p = malloc(np_ * sizeof(double));
    for (size_t i = 0; i < np_; i++) { p[i] = pv[i] - mean; norm += p[i] * p[i]; }
    norm = sqrt(norm);
    if (norm <= 1e-9) { free(p); return 0.0; }
    size_t lags[5], best = 0;
    double bc = 0.0;
    int k = envelope_lags(full, nf, pv, np_, lags, 5);
    for (int i = 0; i < k; i++) {
        double c;
        size_t off = refine(full, nf, p, np_, norm, lags[i] * HOP, 2 * HOP, &c);
        if (c > bc) { bc = c; best = off; }
    }
    free(p);
    *conf = bc < 0 ? 0 : bc > 1 ? 1 : bc;
    return (double)best / SR;
}

static int cmp_double(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return x < y ? -1 : x > y ? 1 : 0;
}

/* First time the song is within 6 dB of its loud level and stays there for 3 s (starts.py guess). */
static double guess(const float *x, size_t len) {
    const double window = 0.5, hold = 3.0, drop_db = 6.0;
    size_t w = (size_t)(window * SR), n = len / w;
    if (n < 2) return 0.0;
    double *db = malloc(n * sizeof(double)), *sorted = malloc(n * sizeof(double)), *smooth = malloc(n * sizeof(double));
    for (size_t i = 0; i < n; i++) {
        double s = 0;
        for (size_t j = 0; j < w; j++) { double v = x[i * w + j]; s += v * v; }
        double rms = sqrt(s / w);
        db[i] = 20 * log10(rms > 1e-6 ? rms : 1e-6);
        sorted[i] = db[i];
    }
    qsort(sorted, n, sizeof(double), cmp_double);
    double pos = 0.9 * (n - 1);   /* np.percentile, linear */
    size_t lo = (size_t)floor(pos);
    double loud = lo + 1 < n ? sorted[lo] + (pos - lo) * (sorted[lo + 1] - sorted[lo]) : sorted[lo];
    for (size_t i = 0; i < n; i++) {   /* mean of this and the next 3 windows (missing ones count as 0) */
        double s = 0;
        for (size_t m = i; m < i + 4 && m < n; m++) s += db[m];
        smooth[i] = s / 4;
    }
    size_t need = (size_t)(hold / window);
    if (need < 1) need = 1;
    double at = 0.0;
    for (size_t i = 0; i < n; i++) {
        int ok = 1;
        for (size_t j = i; j < i + need && j < n; j++) if (!(smooth[j] >= loud - drop_db)) { ok = 0; break; }
        if (ok) { at = i * window; break; }
    }
    free(db); free(sorted); free(smooth);
    return at;
}

static double clamp_start(double seconds, double duration) {
    double s = seconds < duration - MIN_PLAY ? seconds : duration - MIN_PLAY;
    return round_to(s > 0 ? s : 0.0, 2);
}

/* ------------------------------------------------------------------ decoding (Media Foundation) */

typedef struct { float *x; size_t n, cap; int sr; } Audio;

static void audio_add(Audio *a, float v) {
    if (a->n == a->cap) {
        a->cap = a->cap ? a->cap * 2 : 1 << 16;
        float *p = realloc(a->x, a->cap * sizeof(float));
        if (!p) ExitProcess(2);
        a->x = p;
    }
    a->x[a->n++] = v;
}

/* Mono float samples at the file's own rate. */
static HRESULT read_all(IMFSourceReader *r, Audio *out) {
    IMFMediaType *mt = NULL, *cur = NULL;
    HRESULT hr = IMFSourceReader_SetStreamSelection(r, (DWORD)MF_SOURCE_READER_ALL_STREAMS, FALSE);
    if (SUCCEEDED(hr)) hr = IMFSourceReader_SetStreamSelection(r, (DWORD)MF_SOURCE_READER_FIRST_AUDIO_STREAM, TRUE);
    if (SUCCEEDED(hr)) hr = MFCreateMediaType(&mt);
    if (SUCCEEDED(hr)) hr = IMFMediaType_SetGUID(mt, &MF_MT_MAJOR_TYPE, &MFMediaType_Audio);
    if (SUCCEEDED(hr)) hr = IMFMediaType_SetGUID(mt, &MF_MT_SUBTYPE, &MFAudioFormat_Float);
    if (SUCCEEDED(hr)) hr = IMFSourceReader_SetCurrentMediaType(r, (DWORD)MF_SOURCE_READER_FIRST_AUDIO_STREAM, NULL, mt);
    if (SUCCEEDED(hr)) hr = IMFSourceReader_GetCurrentMediaType(r, (DWORD)MF_SOURCE_READER_FIRST_AUDIO_STREAM, &cur);
    UINT32 ch = 0, rate = 0;
    if (SUCCEEDED(hr)) hr = IMFMediaType_GetUINT32(cur, &MF_MT_AUDIO_NUM_CHANNELS, &ch);
    if (SUCCEEDED(hr)) hr = IMFMediaType_GetUINT32(cur, &MF_MT_AUDIO_SAMPLES_PER_SECOND, &rate);
    if (SUCCEEDED(hr) && (ch == 0 || rate == 0)) hr = E_FAIL;
    if (mt) IMFMediaType_Release(mt);
    if (cur) IMFMediaType_Release(cur);
    if (FAILED(hr)) return hr;
    out->sr = (int)rate;
    for (;;) {
        DWORD flags = 0;
        IMFSample *s = NULL;
        hr = IMFSourceReader_ReadSample(r, (DWORD)MF_SOURCE_READER_FIRST_AUDIO_STREAM, 0, NULL, &flags, NULL, &s);
        if (FAILED(hr)) return hr;
        if (s) {
            IMFMediaBuffer *mb = NULL;
            if (SUCCEEDED(IMFSample_ConvertToContiguousBuffer(s, &mb))) {
                BYTE *data = NULL;
                DWORD len = 0;
                if (SUCCEEDED(IMFMediaBuffer_Lock(mb, &data, NULL, &len))) {
                    const float *f = (const float *)data;
                    size_t frames = len / sizeof(float) / ch;
                    for (size_t i = 0; i < frames; i++) {
                        float sum = 0;
                        for (UINT32 c = 0; c < ch; c++) sum += f[i * ch + c];
                        audio_add(out, sum / (float)ch);
                    }
                    IMFMediaBuffer_Unlock(mb);
                }
                IMFMediaBuffer_Release(mb);
            }
            IMFSample_Release(s);
        }
        if (flags & MF_SOURCE_READERF_ENDOFSTREAM) break;
        if (flags & MF_SOURCE_READERF_ERROR) return E_FAIL;
    }
    return out->n ? S_OK : E_FAIL;
}

/* Windowed-sinc resampling to SR (Blackman window, 16 zero crossings, cut-off just under the lower Nyquist). */
static void resample(Audio *a) {
    if (a->sr == SR || a->n == 0) return;
    const int ZC = 16, TAB = 512;
    double ratio = (double)a->sr / SR;                    /* input samples per output sample */
    double fc = 0.5 * 0.97 * (SR < a->sr ? (double)SR / a->sr : 1.0);   /* cycles per input sample */
    double half = ZC / (2 * fc);                         /* kernel half-width in input samples */
    size_t tl = (size_t)ceil(half * TAB) + 2;
    double *tab = malloc(tl * sizeof(double));
    for (size_t i = 0; i < tl; i++) {
        double t = (double)i / TAB, u = t / half;
        double s = t == 0 ? 1.0 : sin(2 * M_PI * fc * t) / (2 * M_PI * fc * t);
        double w = u >= 1 ? 0 : 0.42 + 0.5 * cos(M_PI * u) + 0.08 * cos(2 * M_PI * u);
        tab[i] = 2 * fc * s * w;
    }
    size_t n_out = (size_t)llround((double)a->n * SR / a->sr);
    float *y = malloc((n_out ? n_out : 1) * sizeof(float));
    long long H = (long long)ceil(half);
    for (size_t i = 0; i < n_out; i++) {
        double t = i * ratio;
        long long c = (long long)floor(t);
        double acc = 0;
        for (long long k = c - H + 1; k <= c + H; k++) {
            if (k < 0 || k >= (long long)a->n) continue;
            double d = fabs(t - (double)k) * TAB;
            size_t j = (size_t)d;
            if (j + 1 >= tl) continue;
            double h = tab[j] + (d - j) * (tab[j + 1] - tab[j]);
            acc += a->x[k] * h;
        }
        y[i] = (float)acc;
    }
    free(tab);
    free(a->x);
    a->x = y; a->n = a->cap = n_out; a->sr = SR;
}

static HRESULT decode_file(const wchar_t *path, Audio *out) {
    IMFSourceReader *r = NULL;
    HRESULT hr = MFCreateSourceReaderFromURL(path, NULL, &r);
    if (SUCCEEDED(hr)) hr = read_all(r, out);
    if (r) IMFSourceReader_Release(r);
    if (SUCCEEDED(hr)) resample(out);
    return hr;
}

static HRESULT decode_memory(const BYTE *data, size_t len, const wchar_t *content_type, Audio *out) {
    IStream *st = SHCreateMemStream(data, (UINT)len);
    IMFByteStream *bs = NULL;
    IMFAttributes *at = NULL;
    IMFSourceReader *r = NULL;
    HRESULT hr = st ? MFCreateMFByteStreamOnStream(st, &bs) : E_OUTOFMEMORY;
    if (SUCCEEDED(hr) && SUCCEEDED(IMFByteStream_QueryInterface(bs, &IID_IMFAttributes, (void **)&at))) {
        IMFAttributes_SetString(at, &MF_BYTESTREAM_CONTENT_TYPE, content_type);
        IMFAttributes_Release(at);
    }
    if (SUCCEEDED(hr)) hr = MFCreateSourceReaderFromByteStream(bs, NULL, &r);
    if (SUCCEEDED(hr)) hr = read_all(r, out);
    if (r) IMFSourceReader_Release(r);
    if (bs) IMFByteStream_Release(bs);
    if (st) IStream_Release(st);
    if (SUCCEEDED(hr)) resample(out);
    return hr;
}

/* ------------------------------------------------------------------ network (WinHTTP) */

/* 1 when url may be fetched for a song preview: https, and the host is apple.com or ends with ".apple.com" (no user
   name, no other port). The iTunes answer names the preview's address, so anything else is refused, never fetched. */
static int preview_url_ok(const wchar_t *url) {
    URL_COMPONENTS uc = {0};
    wchar_t host[256];
    uc.dwStructSize = sizeof uc;
    uc.lpszHostName = host; uc.dwHostNameLength = 256;
    uc.dwSchemeLength = 1; uc.dwUserNameLength = 1; uc.dwUrlPathLength = 1;
    if (!url || !WinHttpCrackUrl(url, 0, 0, &uc)) return 0;
    if (uc.nScheme != INTERNET_SCHEME_HTTPS || uc.nPort != INTERNET_DEFAULT_HTTPS_PORT) return 0;
    if (uc.lpszUserName && uc.dwUserNameLength) return 0;
    size_t n = wcslen(host);
    if (!n || host[n - 1] == L'.') return 0;
    if (!_wcsicmp(host, L"apple.com")) return 1;
    return n > 10 && !_wcsicmp(host + n - 10, L".apple.com");
}

/* GET url -> bytes (HTTP 200 only); NULL on any failure. Redirects are never followed (a redirect answer is not 200,
   so it fails), so a request can only reach the host it names. */
static BYTE *http_get(const wchar_t *url, size_t *len_out) {
    URL_COMPONENTS uc = {0};
    wchar_t host[256], path[4096];
    uc.dwStructSize = sizeof uc;
    uc.lpszHostName = host; uc.dwHostNameLength = 256;
    uc.lpszUrlPath = path; uc.dwUrlPathLength = 4096;
    uc.dwSchemeLength = 1; uc.dwExtraInfoLength = 1;
    *len_out = 0;
    if (!WinHttpCrackUrl(url, 0, 0, &uc)) return NULL;
    if (uc.lpszExtraInfo && uc.dwExtraInfoLength) {   /* the query string belongs to the request path */
        size_t pl = wcslen(path);
        if (pl + uc.dwExtraInfoLength >= 4096) return NULL;
        wcsncat(path, uc.lpszExtraInfo, uc.dwExtraInfoLength);
    }
    HINTERNET s = WinHttpOpen(USER_AGENT, 4 /* WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY */, WINHTTP_NO_PROXY_NAME,
                              WINHTTP_NO_PROXY_BYPASS, 0);
    if (!s) s = WinHttpOpen(USER_AGENT, WINHTTP_ACCESS_TYPE_DEFAULT_PROXY, WINHTTP_NO_PROXY_NAME,
                            WINHTTP_NO_PROXY_BYPASS, 0);
    if (!s) return NULL;
    WinHttpSetTimeouts(s, NET_TIMEOUT_MS, NET_TIMEOUT_MS, NET_TIMEOUT_MS, NET_TIMEOUT_MS);
    HINTERNET c = WinHttpConnect(s, host, uc.nPort, 0), q = NULL;
    BYTE *data = NULL;
    size_t n = 0, cap = 0;
    int ok = 0;
    if (c) q = WinHttpOpenRequest(c, L"GET", path, NULL, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES,
                                  uc.nScheme == INTERNET_SCHEME_HTTPS ? WINHTTP_FLAG_SECURE : 0);
    if (q) {
        DWORD never = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
        if (!WinHttpSetOption(q, WINHTTP_OPTION_REDIRECT_POLICY, &never, sizeof never)) {
            WinHttpCloseHandle(q);
            q = NULL;
        }
    }
    if (q && WinHttpSendRequest(q, WINHTTP_NO_ADDITIONAL_HEADERS, 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0) &&
        WinHttpReceiveResponse(q, NULL)) {
        DWORD status = 0, sz = sizeof status;
        if (WinHttpQueryHeaders(q, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX,
                                &status, &sz, WINHTTP_NO_HEADER_INDEX) && status == 200) {
            ok = 1;
            for (;;) {
                DWORD avail = 0, got = 0;
                if (!WinHttpQueryDataAvailable(q, &avail)) { ok = 0; break; }
                if (!avail) break;
                if (n + avail > MAX_DOWNLOAD) { ok = 0; break; }
                if (n + avail + 1 > cap) {
                    cap = (n + avail + 1) * 2;
                    BYTE *p = realloc(data, cap);
                    if (!p) { ok = 0; break; }
                    data = p;
                }
                if (!WinHttpReadData(q, data + n, avail, &got)) { ok = 0; break; }
                n += got;
            }
        }
    }
    if (q) WinHttpCloseHandle(q);
    if (c) WinHttpCloseHandle(c);
    WinHttpCloseHandle(s);
    if (!ok || !data) { free(data); return NULL; }
    data[n] = 0;
    *len_out = n;
    return data;
}

/* ------------------------------------------------------------------ JSON (just enough to read iTunes results) */

typedef struct JV JV;
struct JV { char t; char *s; double num; int n, cap; char **keys; JV **vals; };
static const char *jp, *jend;

static void jws(void) { while (jp < jend && (*jp == ' ' || *jp == '\t' || *jp == '\n' || *jp == '\r')) jp++; }
static JV *jnew(char t) { JV *v = calloc(1, sizeof *v); v->t = t; return v; }
static void jpush(JV *o, char *k, JV *v) {
    if (o->n == o->cap) {
        o->cap = o->cap ? o->cap * 2 : 8;
        o->keys = realloc(o->keys, o->cap * sizeof(char *));
        o->vals = realloc(o->vals, o->cap * sizeof(JV *));
    }
    o->keys[o->n] = k; o->vals[o->n++] = v;
}
static int hex4(const char *s, unsigned *out) {
    unsigned v = 0;
    for (int i = 0; i < 4; i++) {
        char c = s[i];
        v <<= 4;
        if (c >= '0' && c <= '9') v |= c - '0';
        else if (c >= 'a' && c <= 'f') v |= c - 'a' + 10;
        else if (c >= 'A' && c <= 'F') v |= c - 'A' + 10;
        else return 0;
    }
    *out = v;
    return 1;
}
static void utf8_put(Buf *b, unsigned cp) {
    char t[4];
    if (cp < 0x80) { t[0] = (char)cp; buf_add(b, t, 1); }
    else if (cp < 0x800) { t[0] = (char)(0xC0 | cp >> 6); t[1] = (char)(0x80 | (cp & 63)); buf_add(b, t, 2); }
    else if (cp < 0x10000) {
        t[0] = (char)(0xE0 | cp >> 12); t[1] = (char)(0x80 | (cp >> 6 & 63)); t[2] = (char)(0x80 | (cp & 63));
        buf_add(b, t, 3);
    } else {
        t[0] = (char)(0xF0 | cp >> 18); t[1] = (char)(0x80 | (cp >> 12 & 63)); t[2] = (char)(0x80 | (cp >> 6 & 63));
        t[3] = (char)(0x80 | (cp & 63));
        buf_add(b, t, 4);
    }
}
static char *jstr(void) {
    Buf b = {0};
    buf_add(&b, "", 0);
    jp++;
    while (jp < jend) {
        char c = *jp++;
        if (c == '"') return b.p;
        if (c != '\\') { buf_add(&b, &c, 1); continue; }
        if (jp >= jend) break;
        c = *jp++;
        switch (c) {
        case 'b': buf_add(&b, "\b", 1); break;
        case 'f': buf_add(&b, "\f", 1); break;
        case 'n': buf_add(&b, "\n", 1); break;
        case 'r': buf_add(&b, "\r", 1); break;
        case 't': buf_add(&b, "\t", 1); break;
        case 'u': {
            unsigned cp, lo;
            if (jend - jp < 4 || !hex4(jp, &cp)) { free(b.p); return NULL; }
            jp += 4;
            if (cp >= 0xD800 && cp < 0xDC00 && jend - jp >= 6 && jp[0] == '\\' && jp[1] == 'u' && hex4(jp + 2, &lo) &&
                lo >= 0xDC00 && lo < 0xE000) {
                cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                jp += 6;
            }
            utf8_put(&b, cp);
            break;
        }
        default: buf_add(&b, &c, 1);
        }
    }
    free(b.p);
    return NULL;
}
static JV *jval(int depth) {
    if (depth > 64) return NULL;
    jws();
    if (jp >= jend) return NULL;
    char c = *jp;
    if (c == '{' || c == '[') {
        JV *o = jnew(c == '{' ? 'o' : 'a');
        char close = c == '{' ? '}' : ']';
        jp++;
        jws();
        if (jp < jend && *jp == close) { jp++; return o; }
        for (;;) {
            char *k = NULL;
            if (o->t == 'o') {
                jws();
                if (jp >= jend || *jp != '"' || !(k = jstr())) return NULL;
                jws();
                if (jp >= jend || *jp++ != ':') return NULL;
            }
            JV *v = jval(depth + 1);
            if (!v) return NULL;
            jpush(o, k, v);
            jws();
            if (jp >= jend) return NULL;
            if (*jp == ',') { jp++; continue; }
            if (*jp == close) { jp++; return o; }
            return NULL;
        }
    }
    if (c == '"') { JV *v = jnew('s'); v->s = jstr(); return v->s ? v : NULL; }
    if (!strncmp(jp, "true", 4) || !strncmp(jp, "null", 4)) { jp += 4; return jnew('z'); }
    if (!strncmp(jp, "false", 5)) { jp += 5; return jnew('z'); }
    char *e;
    double d = strtod(jp, &e);
    if (e == jp) return NULL;
    jp = e;
    JV *v = jnew('n');
    v->num = d;
    return v;
}
static JV *jget(const JV *o, const char *key) {
    if (!o || o->t != 'o') return NULL;
    for (int i = 0; i < o->n; i++) if (o->keys[i] && !strcmp(o->keys[i], key)) return o->vals[i];
    return NULL;
}
static const char *jgets(const JV *o, const char *key) {
    const JV *v = jget(o, key);
    return v && v->t == 's' ? v->s : NULL;
}

/* ------------------------------------------------------------------ title and artist folding (tools/names.py) */

static wchar_t spell(wchar_t c, const wchar_t **two) {
    static const struct { wchar_t c; const wchar_t *s; } map[] = {
        {0x00DF, L"ss"}, {0x00E6, L"ae"}, {0x00C6, L"ae"}, {0x00F8, L"o"}, {0x00D8, L"o"}, {0x00F0, L"d"},
        {0x00D0, L"d"}, {0x00FE, L"th"}, {0x00DE, L"th"}, {0x0153, L"oe"}, {0x0152, L"oe"}, {0x0142, L"l"},
        {0x0141, L"l"}, {0x0111, L"d"}, {0x0110, L"d"}};
    for (size_t i = 0; i < sizeof map / sizeof *map; i++) if (map[i].c == c) { *two = map[i].s; return 0; }
    *two = NULL;
    return c;
}

/* _ascii_words joined by single spaces (an empty string when there are none). */
static char *ascii_words(const wchar_t *text) {
    size_t tl = wcslen(text);
    wchar_t *sp = malloc((tl * 2 + 1) * sizeof(wchar_t));
    size_t n = 0;
    for (size_t i = 0; i < tl; i++) {
        const wchar_t *two;
        wchar_t c = spell(text[i], &two);
        if (two) { while (*two) sp[n++] = *two++; }
        else sp[n++] = c;
    }
    sp[n] = 0;
    int need = n ? NormalizeString(NormalizationKD, sp, (int)n, NULL, 0) : 0;
    wchar_t *nk = NULL;
    int nn = 0;
    if (need > 0) {
        for (int tries = 0; tries < 4; tries++) {
            nk = realloc(nk, (need + 1) * sizeof(wchar_t));
            nn = NormalizeString(NormalizationKD, sp, (int)n, nk, need);
            if (nn > 0) break;
            if (GetLastError() != ERROR_INSUFFICIENT_BUFFER) { nn = 0; break; }
            need = -nn > need ? -nn : need * 2;
        }
    }
    if (nn <= 0) { free(nk); nk = sp; nn = (int)n; sp = NULL; }   /* not normalisable: use the text as it is */
    Buf b = {0};
    buf_add(&b, "", 0);
    int in_word = 0;
    for (int i = 0; i < nn; i++) {
        wchar_t c = nk[i];
        if (c >= 128) continue;                       /* combining marks and the rest of non-ASCII drop out */
        char a = (char)tolower((int)c);
        if (a == '-' || a == '_' || a == '/') a = ' ';
        if (a == ' ') { in_word = 0; continue; }
        if (!((a >= 'a' && a <= 'z') || (a >= '0' && a <= '9'))) continue;
        if (!in_word && b.n) buf_add(&b, " ", 1);
        buf_add(&b, &a, 1);
        in_word = 1;
    }
    free(sp); free(nk);
    return b.p;
}

static int word_in(const char *w, size_t len, const char *const *set) {
    for (; *set; set++) if (strlen(*set) == len && !strncmp(*set, w, len)) return 1;
    return 0;
}

/* Accent-folded, lower case, punctuation and Jr./Sr./II/III/IV dropped (names.py fold). */
static char *fold(const wchar_t *name) {
    static const char *const suffixes[] = {"jr", "sr", "ii", "iii", "iv", NULL};
    char *words = ascii_words(name ? name : L"");
    Buf b = {0};
    buf_add(&b, "", 0);
    for (const char *p = words; *p;) {
        const char *e = strchr(p, ' ');
        size_t len = e ? (size_t)(e - p) : strlen(p);
        if (!word_in(p, len, suffixes)) { if (b.n) buf_add(&b, " ", 1); buf_add(&b, p, len); }
        p += len;
        if (*p == ' ') p++;
    }
    if (!b.n) { free(b.p); return words; }   /* only suffix words: keep them */
    free(words);
    return b.p;
}

static int is_version_note(const wchar_t *text, size_t len) {
    static const char *const words[] = {"clean", "explicit", "dirty", "radio", "edit", "remaster", "remastered",
        "version", "mono", "stereo", "single", "album", "feat", "ft", "featuring", "with", "prod", "bonus", "deluxe",
        "official", "audio", "lyrics", "lyric", "video", "visualizer", "censored", NULL};
    wchar_t *t = malloc((len + 1) * sizeof(wchar_t));
    wmemcpy(t, text, len);
    t[len] = 0;
    char *aw = ascii_words(t);
    int hit = 0;
    for (const char *p = aw; *p && !hit;) {
        const char *e = strchr(p, ' ');
        size_t wl = e ? (size_t)(e - p) : strlen(p);
        hit = word_in(p, wl, words);
        p += wl;
        if (*p == ' ') p++;
    }
    free(aw);
    if (!hit) {   /* \s*\d{4}\s* */
        size_t i = 0, d = 0;
        while (i < len && iswspace(t[i])) i++;
        while (i < len && t[i] >= '0' && t[i] <= '9') { i++; d++; }
        while (i < len && iswspace(t[i])) i++;
        hit = d == 4 && i == len;
    }
    free(t);
    return hit;
}

static int is_dash(wchar_t c) { return c == L'-' || c == 0x2013 || c == 0x2014; }

/* Folded song title without version notes (names.py core_title). */
static char *core_title(const wchar_t *title) {
    size_t tl = wcslen(title);
    wchar_t *t = malloc((tl + 1) * sizeof(wchar_t));
    size_t n = 0;
    /* bracketed notes: (Clean), [Official Video], (feat. X), (2002 Remaster) */
    for (size_t i = 0; i < tl;) {
        if (title[i] == L'(' || title[i] == L'[') {
            size_t j = i + 1;
            while (j < tl && title[j] != L')' && title[j] != L']') j++;
            if (j < tl) {
                if (is_version_note(title + i + 1, j - i - 1)) t[n++] = L' ';
                else { wmemcpy(t + n, title + i, j - i + 1); n += j - i + 1; }
                i = j + 1;
                continue;
            }
        }
        t[n++] = title[i++];
    }
    t[n] = 0;
    /* dash notes, repeated for chained notes */
    for (;;) {
        size_t d = n;
        for (size_t i = n; i-- > 0;) if (is_dash(t[i])) { d = i; break; }
        if (d == n || d == 0 || d + 1 >= n || !iswspace(t[d - 1]) || !iswspace(t[d + 1])) break;
        if (!is_version_note(t + d + 2, n - d - 2)) break;
        n = d - 1;
        t[n] = 0;
    }
    /* trailing "feat. X" / "ft. X" outside brackets */
    for (size_t i = 0; i < n; i++) {
        if (!iswspace(t[i])) continue;
        const wchar_t *r = t + i + 1;
        size_t left = n - i - 1;
        int cut = 0;
        static const wchar_t *const alts[] = {L"feat", L"ft"};
        for (int a = 0; a < 2 && !cut; a++) {
            size_t al = wcslen(alts[a]);
            if (left > al && !_wcsnicmp(r, alts[a], al)) {
                if (r[al] == L'.' && left > al + 1 && iswspace(r[al + 1])) cut = 1;
                else if (iswspace(r[al])) cut = 1;
            }
        }
        if (!cut && left > 9 && !_wcsnicmp(r, L"featuring", 9) && iswspace(r[9])) cut = 1;
        if (cut) { n = i; t[n] = 0; break; }
    }
    char *out = fold(t);
    free(t);
    return out;
}

static int is_word(wchar_t c) { return iswalnum(c) || c == L'_'; }

/* Length of an artist separator at t[i] (names.py _ARTIST_SPLIT), 0 when there is none. */
static size_t artist_sep(const wchar_t *t, size_t len, size_t i) {
    wchar_t c = t[i];
    if (c == L',' || c == L';' || c == L'&' || c == L'/' || c == L'+') return 1;
    int start = i == 0 || !is_word(t[i - 1]);
    if (!start) return 0;
    static const wchar_t *const dotted[] = {L"feat", L"ft"};
    for (int a = 0; a < 2; a++) {
        size_t al = wcslen(dotted[a]);
        if (len - i >= al && !_wcsnicmp(t + i, dotted[a], al) && is_word(t[i])) {
            return al + (i + al < len && t[i + al] == L'.');
        }
    }
    static const wchar_t *const whole[] = {L"featuring", L"with", L"x", L"and"};
    for (int a = 0; a < 4; a++) {
        size_t al = wcslen(whole[a]);
        if (len - i >= al && !_wcsnicmp(t + i, whole[a], al) && (i + al == len || !is_word(t[i + al]))) return al;
    }
    return 0;
}

typedef struct { char **v; int n; } Set;
static void set_add(Set *s, char *v) {
    if (!*v) { free(v); return; }
    for (int i = 0; i < s->n; i++) if (!strcmp(s->v[i], v)) { free(v); return; }
    s->v = realloc(s->v, (s->n + 1) * sizeof(char *));
    s->v[s->n++] = v;
}

/* Folded artist names in a credit: the whole credit plus each part (names.py artist_parts). */
static Set artist_parts(const wchar_t *artist) {
    Set s = {0};
    set_add(&s, fold(artist));
    size_t len = wcslen(artist), from = 0;
    wchar_t *part = malloc((len + 1) * sizeof(wchar_t));
    for (size_t i = 0; i <= len;) {
        size_t sep = i < len ? artist_sep(artist, len, i) : 0;
        if (i == len || sep) {
            wmemcpy(part, artist + from, i - from);
            part[i - from] = 0;
            set_add(&s, fold(part));
            if (i == len) break;
            i += sep;
            from = i;
        } else i++;
    }
    free(part);
    return s;
}

static int set_has(const Set *s, const char *v) {
    for (int i = 0; i < s->n; i++) if (!strcmp(s->v[i], v)) return 1;
    return 0;
}

/* names.py artist_match(file_artist, [db_artist]). */
static int artist_match(const wchar_t *file_artist, const wchar_t *db_artist) {
    char *want = fold(db_artist);
    int hit = 0;
    if (*want) { Set s = artist_parts(file_artist); hit = set_has(&s, want); }
    free(want);
    return hit;
}

/* ------------------------------------------------------------------ iTunes */

static void quote_plus(Buf *b, const char *s) {
    for (; *s; s++) {
        unsigned char c = (unsigned char)*s;
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '.' ||
            c == '-' || c == '~') buf_add(b, s, 1);
        else if (c == ' ') buf_add(b, "+", 1);
        else buf_fmt(b, "%%%02X", c);
    }
}

/* previewUrl of the first iTunes result whose title and artist fold-match the song, else NULL (pick_itunes). */
static char *itunes_preview_url(const wchar_t *title, const wchar_t *artist) {
    char *want = core_title(title);
    if (!*want) { free(want); return NULL; }
    char *ta = w2u(artist), *tt = w2u(title);
    Buf term = {0}, url = {0};
    buf_add(&term, "", 0);
    buf_str(&term, ta);
    buf_str(&term, " ");
    buf_str(&term, tt);
    buf_str(&url, "https://itunes.apple.com/search?term=");
    quote_plus(&url, term.p);
    buf_str(&url, "&entity=song&limit=5");
    wchar_t *wurl = u2w(url.p);
    size_t len;
    BYTE *body = http_get(wurl, &len);
    char *found = NULL;
    if (body) {
        jp = (const char *)body;
        jend = jp + len;
        JV *root = jval(0);
        JV *res = jget(root, "results");
        for (int i = 0; res && res->t == 'a' && i < res->n && !found; i++) {
            const JV *r = res->vals[i];
            const char *name = jgets(r, "trackName"), *by = jgets(r, "artistName"), *pv = jgets(r, "previewUrl");
            if (!pv || !*pv) continue;
            wchar_t *wn = u2w(name ? name : ""), *wb = u2w(by ? by : "");
            char *core = core_title(wn);
            if (!strcmp(core, want) && (artist_match(wb, artist) || artist_match(artist, wb))) found = _strdup(pv);
            free(core); free(wn); free(wb);
        }
    }
    free(body); free(wurl); free(url.p); free(term.p); free(ta); free(tt); free(want);
    return found;
}

/* ------------------------------------------------------------------ commands */

static int print_start(double seconds, const char *method, double conf) {
    Buf b = {0};
    buf_str(&b, "{\"seconds\": ");
    json_num(&b, seconds, 2);
    buf_str(&b, ", \"method\": ");
    json_str(&b, method);
    buf_str(&b, ", \"confidence\": ");
    json_num(&b, conf, 3);
    buf_str(&b, "}");
    out_write(&b);
    return 0;
}

/* starts.py start_for, without the YouTube method: preview when it matches, else the loudness guess. */
static int finish_start(const Audio *full, const Audio *pv) {
    double duration = (double)full->n / SR;
    if (pv && pv->n) {
        double conf;
        double off = align(full->x, full->n, pv->x, pv->n, &conf);
        if (conf >= PREVIEW_MIN_CONF) return print_start(clamp_start(off, duration), "preview", round_to(conf, 3));
    }
    return print_start(clamp_start(guess(full->x, full->n), duration), "guess", 0.2);
}

static int cmd_start(const wchar_t *file, const wchar_t *title, const wchar_t *artist) {
    Audio full = {0}, pv = {0};
    if (FAILED(decode_file(file, &full))) return fail("The song file could not be read.");
    char *url = itunes_preview_url(title, artist);
    if (url) {
        wchar_t *wurl = u2w(url);
        if (preview_url_ok(wurl)) {                     /* else: not Apple's, never fetched; the guess is used */
            size_t len;
            BYTE *data = http_get(wurl, &len);
            if (data && FAILED(decode_memory(data, len, L"audio/mp4", &pv))) pv.n = 0;   /* no AAC decoder: guess */
            free(data);
        }
        free(wurl); free(url);
    }
    return finish_start(&full, &pv);
}

static int cmd_align(const wchar_t *file, const wchar_t *preview) {
    Audio full = {0}, pv = {0};
    if (FAILED(decode_file(file, &full))) return fail("The song file could not be read.");
    if (FAILED(decode_file(preview, &pv))) pv.n = 0;
    return finish_start(&full, &pv);
}

static char *prop_text(IPropertyStore *ps, const PROPERTYKEY *key) {
    PROPVARIANT pv;
    PropVariantInit(&pv);
    char *out = NULL;
    if (SUCCEEDED(IPropertyStore_GetValue(ps, key, &pv)) && pv.vt != VT_EMPTY) {
        PWSTR w = NULL;
        if (SUCCEEDED(PropVariantToStringAlloc(&pv, &w)) && w) {
            if (*w) out = w2u(w);
            CoTaskMemFree(w);
        }
    }
    PropVariantClear(&pv);
    return out;
}

static int cmd_tags(const wchar_t *file) {
    IMFSourceReader *r = NULL;
    if (GetFileAttributesW(file) == INVALID_FILE_ATTRIBUTES) return fail("The song file is not there.");
    if (FAILED(MFCreateSourceReaderFromURL(file, NULL, &r))) return fail("The song file could not be read.");
    double duration = -1;
    PROPVARIANT pv;
    PropVariantInit(&pv);
    if (SUCCEEDED(IMFSourceReader_GetPresentationAttribute(r, (DWORD)MF_SOURCE_READER_MEDIASOURCE, &MF_PD_DURATION, &pv))
        && pv.vt == VT_UI8) duration = (double)pv.uhVal.QuadPart / 1e7;
    PropVariantClear(&pv);
    IPropertyStore *ps = NULL;
    if (FAILED(IMFSourceReader_GetServiceForStream(r, (DWORD)MF_SOURCE_READER_MEDIASOURCE, &MF_PROPERTY_HANDLER_SERVICE,
                                                   &IID_IPropertyStore, (void **)&ps)))
        ps = NULL;
    if (!ps && FAILED(SHGetPropertyStoreFromParsingName(file, NULL, GPS_DEFAULT, &IID_IPropertyStore, (void **)&ps)))
        ps = NULL;
    char *title = ps ? prop_text(ps, &PKEY_Title) : NULL, *artist = ps ? prop_text(ps, &PKEY_Music_Artist) : NULL;
    if (ps) IPropertyStore_Release(ps);
    IMFSourceReader_Release(r);
    Buf b = {0};
    buf_str(&b, "{\"title\": ");
    json_str(&b, title);
    buf_str(&b, ", \"artist\": ");
    json_str(&b, artist);
    buf_str(&b, ", \"duration\": ");
    if (duration >= 0) json_num(&b, round_to(duration, 3), 3); else buf_str(&b, "null");
    buf_str(&b, "}");
    out_write(&b);
    return 0;
}

int wmain(int argc, wchar_t **argv) {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    if (argc < 2) return fail("Say what to do: tags <file>, start <file> <title> <artist> or align <file> <preview>.");
    if (FAILED(CoInitializeEx(NULL, COINIT_MULTITHREADED))) return fail("Windows could not start its media services.");
    if (FAILED(MFStartup(MF_VERSION, MFSTARTUP_NOSOCKET)))
        return fail("Windows Media Foundation is not available on this PC.");
    int rc;
    if (!wcscmp(argv[1], L"tags") && argc == 3) rc = cmd_tags(argv[2]);
    else if (!wcscmp(argv[1], L"start") && argc == 5) rc = cmd_start(argv[2], argv[3], argv[4]);
    else if (!wcscmp(argv[1], L"align") && argc == 4) rc = cmd_align(argv[2], argv[3]);
    else if (!wcscmp(argv[1], L"checkurl") && argc == 3) {   /* hidden, for tests: would this preview address be used? */
        Buf b = {0};
        buf_str(&b, preview_url_ok(argv[2]) ? "allowed" : "refused");
        out_write(&b);
        free(b.p);
        rc = 0;
    }
    else rc = fail("Say what to do: tags <file>, start <file> <title> <artist> or align <file> <preview>.");
    MFShutdown();
    CoUninitialize();
    return rc;
}
