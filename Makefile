.PHONY: install check quality test test-tor test-qemu test-qemu-debian test-docker test-all

PREFIX := $(HOME)/.local
PYTHON := python3
QUALITY := quality

install:
	chmod +x main.py
	install -d $(PREFIX)/bin
	ln -sf $(CURDIR)/main.py $(PREFIX)/bin/lim
	@echo "Installed lim to $(PREFIX)/bin/lim"

check: quality test

quality:
	$(QUALITY) check --all

test:
	$(PYTHON) -m pytest

test-tor:
	LIM_E2E_TOR=1 $(PYTHON) -m pytest tests/e2e/test_tor_unlock_e2e.py -v

test-qemu:
	LIM_E2E_QEMU=1 $(PYTHON) -m pytest tests/e2e/test_qemu_unlock_e2e.py -v -s

test-qemu-debian:
	LIM_E2E_QEMU=1 LIM_E2E_OS=debian $(PYTHON) -m pytest tests/e2e/test_qemu_unlock_e2e.py -v -s

test-docker:
	LIM_E2E_DOCKER=1 $(PYTHON) -m pytest tests/e2e/test_distro_hostkeys_e2e.py -v

test-all:
	LIM_E2E_TOR=1 LIM_E2E_QEMU=1 LIM_E2E_DOCKER=1 $(PYTHON) -m pytest -v -s
