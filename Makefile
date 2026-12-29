.PHONY: install install-skills install-hooks check quality test test-unit test-e2e-root test-guided-arch test-guided-raspios test-fuse test-tor test-qemu test-qemu-debian test-qemu-tor test-qemu-aarch64 test-qemu-boot-update test-qemu-boot-update-remote test-qemu-tang test-qemu-missing-disk test-docker test-package-hooks test-remote-integration test-all

PREFIX := $(HOME)/.local
PYTHON := python3
QUALITY := quality
PYTEST := $(PYTHON) -m pytest $(PYTEST_FLAGS)
HEAVY := e2e_root or e2e_fuse or e2e_vm or e2e_net or e2e_docker
GUIDED_TEST := tests/e2e/image/guided/weekly/test_guided_net_e2e.py
QEMU_TEST := tests/e2e/vm/test_qemu_unlock_e2e.py
REMOTE_INTEGRATION := tests/integration
PACKAGE_HOOKS := tests/e2e/image/flow/packages
LIMIT_MINUTES := 320

install:
	chmod +x main.py
	install -d $(PREFIX)/bin
	ln -sf $(CURDIR)/main.py $(PREFIX)/bin/lim
	@echo "Installed lim to $(PREFIX)/bin/lim"

check: quality test

install-hooks:
	git config core.hooksPath .githooks
	@echo "Git hooks: pre-commit runs make quality test-unit, pre-push runs make test"

install-skills:
	install -d "$(HOME)/.agents/skills" "$(HOME)/.claude/skills"
	ln -sfn -t "$(HOME)/.agents/skills" "$(CURDIR)"/skills/*
	ln -sfn -t "$(HOME)/.claude/skills" "$(CURDIR)"/skills/*
	@echo "Linked lim skills into $(HOME)/.agents/skills and $(HOME)/.claude/skills"

quality:
	$(QUALITY) check --all

test:
	$(PYTEST)

test-all:
	LIM_E2E_LIMIT_MINUTES=$(LIMIT_MINUTES) $(PYTEST) -m "" -v -s

test-docker:
	$(PYTEST) -m e2e_docker --ignore=$(REMOTE_INTEGRATION) -v

test-e2e-root:
	sudo env "PATH=$$PATH" $(PYTEST) -m "e2e_root and not e2e_net" -v

test-fuse:
	$(PYTEST) -m e2e_fuse -v

test-guided-arch test-guided-raspios: test-guided-%:
	sudo env "PATH=$$PATH" LIM_E2E_LIMIT_MINUTES=$(LIMIT_MINUTES) $(PYTEST) -m "e2e_root and e2e_net" $(GUIDED_TEST) -k $* -v -s

test-package-hooks:
	sudo env "PATH=$$PATH" $(PYTEST) -m "e2e_root and e2e_net" $(PACKAGE_HOOKS) -v -s

test-qemu:
	$(PYTEST) -m e2e_vm $(QEMU_TEST) -v -s

test-qemu-aarch64:
	LIM_E2E_OS=debian LIM_E2E_ARCH=aarch64 $(PYTEST) -m e2e_vm $(QEMU_TEST) -v -s

test-qemu-boot-update:
	$(PYTEST) -m e2e_vm tests/e2e/vm/test_qemu_boot_update_e2e.py -v -s

test-qemu-boot-update-remote:
	$(PYTEST) -m e2e_vm tests/e2e/vm/test_qemu_boot_update_remote_e2e.py -v -s

test-qemu-debian:
	LIM_E2E_OS=debian $(PYTEST) -m e2e_vm $(QEMU_TEST) -v -s

test-qemu-missing-disk:
	$(PYTEST) -m e2e_vm tests/e2e/vm/test_qemu_missing_disk_e2e.py -v -s

test-qemu-tang:
	$(PYTEST) -m e2e_vm tests/e2e/vm/test_qemu_tang_e2e.py -v -s

test-qemu-tor:
	LIM_E2E_OS=debian LIM_E2E_TRANSPORT=tor $(PYTEST) -m e2e_vm $(QEMU_TEST) -v -s

test-remote-integration:
	$(PYTEST) -m e2e_docker $(REMOTE_INTEGRATION) -v

test-tor:
	$(PYTEST) -m "e2e_net and not e2e_vm and not e2e_root" -v

test-unit:
	$(PYTEST) -m "not e2e and not ($(HEAVY))"
