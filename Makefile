.DEFAULT_GOAL := doctor
.PHONY: init doctor preview build build-pages opencode-sbx

QUARTO ?= quarto
QUARTO_VERSION := 1.10.18
UV_VERSION := 0.11.29
GITLEAKS_VERSION := 8.30.1
PORT ?= 4200
SOURCES ?= 1
ATLAS_UV = UV_PROJECT_ENVIRONMENT=.venv uv --directory . --project .

init:
	@test -x .githooks/pre-commit || { echo 'The Atlas pre-commit hook is missing or not executable.' >&2; exit 1; }
	@prefix=$$(git rev-parse --show-prefix) && test -z "$$prefix" || { echo 'Run make init from the Atlas Git root.' >&2; exit 1; }; \
	if path=$$(git config --get core.hooksPath); then \
		test "$$path" = .githooks || { echo 'A different Git hooks path is already configured; see README.md.' >&2; exit 1; }; \
	else \
		test "$$?" -eq 1 || exit 1; \
		hooks=$$(git rev-parse --git-path hooks) || exit 1; \
		for hook in "$$hooks"/* "$$hooks"/.*; do \
			case "$$hook" in *.sample) continue ;; esac; \
			if test -f "$$hook" && test -x "$$hook"; then \
				echo 'Existing Git hooks would be bypassed; see README.md.' >&2; exit 1; \
			fi; \
		done; \
	fi
	@set -eu; \
	for field in name email; do \
		[ -n "$$(git config --get "user.$$field" || :)" ] && continue; \
		[ -t 0 ] || { echo "Set user.$$field with git config --local or run make init in a terminal." >&2; exit 1; }; \
		printf 'Git %s: ' "$$field" >&2; \
		IFS= read -r value && [ -n "$$value" ] || exit 1; \
		git config --local -- "user.$$field" "$$value"; \
	done; \
	git config --local user.useConfigOnly true
	@set -eu; \
	if ! command -v gitleaks >/dev/null 2>&1; then \
		if [ ! -x "$$HOME/.local/bin/gitleaks" ]; then \
			case "$$(uname -s)/$$(uname -m)" in \
				Linux/x86_64) platform=linux_x64; hash=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb ;; \
				Linux/aarch64|Linux/arm64) platform=linux_arm64; hash=e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080 ;; \
				Darwin/x86_64) platform=darwin_x64; hash=dfe101a4db2255fc85120ac7f3d25e4342c3c20cf749f2c20a18081af1952709 ;; \
				Darwin/arm64) platform=darwin_arm64; hash=b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5 ;; \
				*) echo 'Unsupported platform; install Gitleaks $(GITLEAKS_VERSION) manually.' >&2; exit 1 ;; \
			esac; \
			tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
			archive="gitleaks_$(GITLEAKS_VERSION)_$$platform.tar.gz"; \
			curl --fail --location --silent --show-error --output "$$tmp/$$archive" \
				"https://github.com/gitleaks/gitleaks/releases/download/v$(GITLEAKS_VERSION)/$$archive"; \
			(cd "$$tmp"; \
				if command -v sha256sum >/dev/null 2>&1; then \
					printf '%s  %s\n' "$$hash" "$$archive" | sha256sum -c -; \
				else \
					printf '%s  %s\n' "$$hash" "$$archive" | shasum -a 256 -c -; \
				fi); \
			tar -xzf "$$tmp/$$archive" -C "$$tmp" gitleaks; \
			"$$tmp/gitleaks" version >/dev/null; \
			mkdir -p "$$HOME/.local/bin"; \
			install -m 755 "$$tmp/gitleaks" "$$HOME/.local/bin/gitleaks"; \
		fi; \
		printf '%s\n' 'For this shell, run: export PATH="$$HOME/.local/bin:$$PATH"'; \
	fi
	@set -eu; \
	if ! command -v uv >/dev/null 2>&1; then \
		export PATH="$$HOME/.local/bin:$$PATH"; \
		if [ ! -x "$$HOME/.local/bin/uv" ]; then \
			tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
			curl --fail --location --silent --show-error --output "$$tmp/uv-installer.sh" \
				"https://github.com/astral-sh/uv/releases/download/$(UV_VERSION)/uv-installer.sh"; \
			UV_INSTALL_DIR="$$HOME/.local/bin" UV_NO_MODIFY_PATH=1 sh "$$tmp/uv-installer.sh"; \
		fi; \
		printf '%s\n' 'For this shell, run: export PATH="$$HOME/.local/bin:$$PATH"'; \
	fi; \
	$(ATLAS_UV) sync --locked; \
	env_file=/etc/sandbox-persistent.sh; \
	if [ -f "$$env_file" ] && [ -w "$$env_file" ]; then \
		for setting in \
			'export PATH="$$HOME/.local/bin:$$PATH"' \
			"alias at='uv run at'"; do \
			grep -Fxq "$$setting" "$$env_file" || printf '\n%s\n' "$$setting" >> "$$env_file"; \
		done; \
		printf '%s\n' 'For this shell, run: . /etc/sandbox-persistent.sh'; \
	fi
	@set -eu; \
	if [ "$$("$(QUARTO)" --version 2>/dev/null || true)" != "$(QUARTO_VERSION)" ]; then \
		test "$(QUARTO)" = quarto || { echo 'QUARTO must provide version $(QUARTO_VERSION).' >&2; exit 1; }; \
		case "$$(uname -s)/$$(uname -m)" in \
			Linux/x86_64) platform=linux-amd64 ;; \
			Linux/aarch64|Linux/arm64) platform=linux-arm64 ;; \
			Darwin/*) platform=macos ;; \
			*) echo 'Unsupported platform; install Quarto $(QUARTO_VERSION) manually.' >&2; exit 1 ;; \
		esac; \
		tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
		dir="$$HOME/.local/share/atlas/quarto-$(QUARTO_VERSION)"; \
		mkdir -p "$$dir" "$$HOME/.local/bin"; \
		curl --fail --location --output "$$tmp/quarto.tar.gz" \
			"https://github.com/quarto-dev/quarto-cli/releases/download/v$(QUARTO_VERSION)/quarto-$(QUARTO_VERSION)-$$platform.tar.gz"; \
		tar -xzf "$$tmp/quarto.tar.gz" -C "$$dir" --strip-components=1; \
		test "$$("$$dir/bin/quarto" --version)" = "$(QUARTO_VERSION)"; \
		ln -sf "$$dir/bin/quarto" "$$HOME/.local/bin/quarto"; \
		printf '%s\n' 'For this shell, run: export PATH="$$HOME/.local/bin:$$PATH"'; \
	fi
	@git config --local core.hooksPath .githooks
	@printf '%s\n' 'Atlas setup complete. The secret-scanning pre-commit hook is enabled for this clone (.githooks).'

preview:
	QUARTO="$(QUARTO)" $(ATLAS_UV) run at cms preview --port $(PORT) $(if $(filter 0,$(SOURCES)),--no-source-browser)

build:
	QUARTO="$(QUARTO)" $(ATLAS_UV) run at cms build

build-pages:
	@if [ -e frontend/_site ] || [ -L frontend/_site ]; then \
		echo 'A Pages build requires a clean checkout without frontend/_site.' >&2; \
		exit 1; \
	fi
	QUARTO="$(QUARTO)" $(ATLAS_UV) run --locked pytest -q tests/test_cms.py tests/test_cms_secrets.py -k 'source_browser or pages_artifact or both_render_profiles or cms_secrets'
	QUARTO="$(QUARTO)" $(ATLAS_UV) run --locked at cms build --for-pages

opencode-sbx:
	sbx run -e OPENCODE_CLI_CONFIG_CONTENT='{"keybinds":{"input.select.all":"ctrl+shift+a","input.select.line.home":"none"}}' opencode-atlas .

doctor:
	@status=0; \
	$(ATLAS_UV) run --locked at cms scan-secrets --workspace || status=1; \
	$(ATLAS_UV) run --locked pytest --cov=atlas --cov-branch --cov-report=term-missing || status=1; \
	exit $$status
