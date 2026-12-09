# Builds bin/ratecalc for linux/x86_64, statically linked and stripped, inside a Debian container, so the
# result is the same on any build machine (including Apple silicon, through Docker's emulation).
#
#   make            build bin/ratecalc
#   make check      run it on sample-leases.csv (needs an x86_64 Linux host or Docker)
#   make clean
#
# Static linking makes the binary independent of the system's C library, so it runs both in the
# container image and in AgentCore's managed Python runtime (the code-zip agent).

IMAGE := public.ecr.aws/docker/library/gcc:14
DOCKER := docker run --rm --platform linux/amd64 -v "$(CURDIR)":/src -w /src $(IMAGE)

bin/ratecalc: ratecalc.c
	mkdir -p bin
	$(DOCKER) gcc -O2 -static -s -Wall -Wextra -o bin/ratecalc ratecalc.c

check: bin/ratecalc
	$(DOCKER) sh -c './bin/ratecalc --version && ./bin/ratecalc --index 3.5 --cap 5 --min-increase 25 --as-of 2026-01-01 < sample-leases.csv'

clean:
	rm -rf bin

.PHONY: check clean
