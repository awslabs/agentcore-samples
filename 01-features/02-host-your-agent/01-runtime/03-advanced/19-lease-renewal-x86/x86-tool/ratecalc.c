/*
 * ratecalc -- lease renewal calculator (the x86-only tool of this sample).
 *
 * Reads leases as CSV on stdin and writes the renewal for each lease as CSV on stdout:
 *
 *   in:  lease_id,tenant,unit,monthly_rent,lease_end      (lease_end as YYYY-MM-DD)
 *   out: lease_id,tenant,unit,lease_end,current_rent,new_rent,increase_usd,increase_pct,status
 *
 * Rules, applied to leases that end within the renewal window (--window days after --as-of):
 *   1. increase = current_rent * index%
 *   2. capped at --cap % of the current rent, and at least --min-increase dollars
 *   3. the new rent is rounded to the nearest $5
 * Leases ending later keep their rent (status "not_due"); leases already ended get "expired".
 * A summary goes to stderr. Exit code 2 means bad arguments, 3 bad input (including a line longer than
 * MAX_LINE or with a field count other than 5).
 *
 *   ratecalc --index 3.5 --cap 5 --min-increase 25 --as-of 2026-01-01 < leases.csv
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define VERSION "ratecalc 2.3.2"
#define MAX_LINE 1024
#define MAX_RENT 1e9   /* dollars; keeps the rounding below within a long */
#define MAX_PCT 1000.0

static void usage(void) {
    fprintf(stderr,
            "usage: ratecalc --index PCT [--cap PCT] [--min-increase USD] [--as-of YYYY-MM-DD] [--window DAYS]\n"
            "       ratecalc --version\n"
            "Reads leases (lease_id,tenant,unit,monthly_rent,lease_end) as CSV on stdin.\n");
}

/* Days since 1970-01-01 for a real calendar date YYYY-MM-DD (1970-9999), or -1 if it isn't one. */
static long parse_date(const char *s) {
    int y, m, d;
    char extra;
    if (strlen(s) != 10 || sscanf(s, "%4d-%2d-%2d%c", &y, &m, &d, &extra) != 3) return -1;
    if (y < 1970 || m < 1 || m > 12 || d < 1 || d > 31) return -1;
    struct tm t = {0};
    t.tm_year = y - 1900;
    t.tm_mon = m - 1;
    t.tm_mday = d;
    t.tm_hour = 12;
    time_t secs = timegm(&t);
    /* timegm normalizes 2026-02-31 to March 3: reject any date it had to move. */
    if (secs < 0 || t.tm_year != y - 1900 || t.tm_mon != m - 1 || t.tm_mday != d) return -1;
    return (long)(secs / 86400);
}

/* A finite number with nothing after it (strtod also accepts "nan" and "inf"). */
static int parse_double(const char *s, double *out) {
    char *end;
    *out = strtod(s, &end);
    return end != s && *end == '\0' && isfinite(*out);
}

/* A whole number in [min, max] with nothing after it. */
static int parse_long(const char *s, long min, long max, long *out) {
    char *end;
    long v = strtol(s, &end, 10);
    if (end == s || *end != '\0' || v < min || v > max) return 0;
    *out = v;
    return 1;
}

/* Splits one CSV line into exactly n fields (no quoting: its format never had any). Stores at most n
 * pointers, so a line with more fields is rejected without writing past the array. */
static int split(char *line, char **fields, int n) {
    int i = 0;
    line[strcspn(line, "\r\n")] = '\0';
    for (char *tok = strtok(line, ","); tok; tok = strtok(NULL, ",")) {
        if (i == n) return 0;
        fields[i++] = tok;
    }
    return i == n;
}

/* Whether fgets read a whole line: it ends in a newline, or the input ended. */
static int whole_line(const char *line, FILE *in) {
    return strchr(line, '\n') != NULL || feof(in);
}

int main(int argc, char **argv) {
    double index = -1, cap = 100, min_increase = 0;
    long as_of = -1, window = 90;

    for (int i = 1; i < argc; i++) {
        const char *a = argv[i], *v = i + 1 < argc ? argv[i + 1] : NULL;
        if (!strcmp(a, "--version")) { puts(VERSION); return 0; }
        if (!strcmp(a, "--help")) { usage(); return 0; }
        if (!v) { usage(); return 2; }
        if (!strcmp(a, "--index")) { if (!parse_double(v, &index)) { usage(); return 2; } }
        else if (!strcmp(a, "--cap")) { if (!parse_double(v, &cap)) { usage(); return 2; } }
        else if (!strcmp(a, "--min-increase")) { if (!parse_double(v, &min_increase)) { usage(); return 2; } }
        else if (!strcmp(a, "--as-of")) { if ((as_of = parse_date(v)) < 0) { usage(); return 2; } }
        else if (!strcmp(a, "--window")) { if (!parse_long(v, 1, 36500, &window)) { usage(); return 2; } }
        else { usage(); return 2; }
        i++;
    }
    if (index < 0 || index > MAX_PCT || cap < 0 || cap > MAX_PCT || min_increase < 0 || min_increase > MAX_RENT) {
        usage();
        return 2;
    }
    if (as_of < 0) as_of = (long)(time(NULL) / 86400);

    char line[MAX_LINE], *f[5];
    int n = 0, due = 0;
    double total = 0;
    if (!fgets(line, sizeof line, stdin)) { fprintf(stderr, "ratecalc: empty input\n"); return 3; }
    if (!whole_line(line, stdin)) { fprintf(stderr, "ratecalc: line 1: longer than %d bytes\n", MAX_LINE - 2); return 3; }
    puts("lease_id,tenant,unit,lease_end,current_rent,new_rent,increase_usd,increase_pct,status");
    for (int lineno = 2; fgets(line, sizeof line, stdin); lineno++) {
        if (!whole_line(line, stdin)) {
            fprintf(stderr, "ratecalc: line %d: longer than %d bytes\n", lineno, MAX_LINE - 2);
            return 3;
        }
        if (line[0] == '\n' || line[0] == '\r') continue;
        double rent;
        long end;
        if (!split(line, f, 5) || !parse_double(f[3], &rent) || rent <= 0 || rent > MAX_RENT || (end = parse_date(f[4])) < 0) {
            fprintf(stderr, "ratecalc: line %d: expected lease_id,tenant,unit,monthly_rent,lease_end\n", lineno);
            return 3;
        }
        double new_rent = rent;
        const char *status = "not_due";
        if (end < as_of) {
            status = "expired";
        } else if (end - as_of <= window) {
            double inc = rent * index / 100.0;
            if (inc > rent * cap / 100.0) inc = rent * cap / 100.0;
            if (inc < min_increase) inc = min_increase;
            new_rent = (double)((long)((rent + inc) / 5.0 + 0.5) * 5);
            status = "renew";
            due++;
            total += new_rent - rent;
        }
        printf("%s,%s,%s,%s,%.2f,%.2f,%.2f,%.2f,%s\n", f[0], f[1], f[2], f[4], rent, new_rent, new_rent - rent,
               (new_rent - rent) / rent * 100.0, status);
        n++;
    }
    fprintf(stderr, "ratecalc: %d leases, %d due for renewal, total monthly increase $%.2f\n", n, due, total);
    return 0;
}
