ENGINE_DIR := $(CURDIR)/infra/engine
SRC_DIR := $(CURDIR)/src
BUILD_DIR := $(CURDIR)/build
EXPORT_DIR := $(BUILD_DIR)/export
QR_DIR := $(BUILD_DIR)/qrcodes
GEN_DIR := $(BUILD_DIR)/generated
MAPS_DIR := $(BUILD_DIR)/maps

export TEXINPUTS := .:$(SRC_DIR)//:$(GEN_DIR)//:$(ENGINE_DIR)/src//:$(CURDIR)/fig//:$(MAPS_DIR)//:$(BUILD_DIR)//:
export LUAINPUTS := .:$(SRC_DIR)//:$(ENGINE_DIR)/src//:
export LUA_PATH := $(ENGINE_DIR)/src/?.lua;;
export CG_EXPORT_DIR := $(EXPORT_DIR)
export CG_QR_DIR := $(QR_DIR)

PYTHON_BIN := $(shell if [ -f ./env/bin/python ]; then echo "./env/bin/python"; elif [ -f ../climbing-guide/scripts/python/.venv/bin/python ]; then echo "../climbing-guide/scripts/python/.venv/bin/python"; else echo "python3"; fi)

all: build

.PHONY: all init-dirs generate-tex render-maps geo geo-sat photo-triage sector-pins build validate check-assets site thecrag-pack test clean

generate-tex: init-dirs
	@$(PYTHON_BIN) scripts/generate_tex.py --out $(GEN_DIR)

render-maps: init-dirs
	@$(PYTHON_BIN) scripts/render_maps.py --build $(BUILD_DIR) --strict

geo: init-dirs
	@$(PYTHON_BIN) scripts/export_geo.py --out $(BUILD_DIR)/geo

geo-sat: init-dirs
	@$(PYTHON_BIN) scripts/fetch_sat_ref.py --out $(BUILD_DIR)/geo/sat_ref --margin 0.20

photo-triage: init-dirs
	@$(PYTHON_BIN) scripts/photo_triage.py --host 0.0.0.0 --port 8765

sector-pins: init-dirs
	@$(PYTHON_BIN) scripts/sector_pins.py --sector $(SECTOR) --out $(BUILD_DIR)/geo/sector_pins

check-assets:
	@$(PYTHON_BIN) scripts/check_assets.py --build $(BUILD_DIR)

site:
	@$(PYTHON_BIN) scripts/build_site.py --build $(BUILD_DIR)

thecrag-pack: render-maps
	@$(PYTHON_BIN) scripts/build_thecrag_pack.py --out $(BUILD_DIR)/thecrag_pack

test:
	@$(PYTHON_BIN) -m pytest -v tests/

init-dirs:
	@mkdir -p $(BUILD_DIR) $(EXPORT_DIR) $(QR_DIR) $(GEN_DIR) $(MAPS_DIR)

build: init-dirs generate-tex render-maps check-assets
	@$(PYTHON_BIN) scripts/write_edition.py --out $(BUILD_DIR)
	@echo "Pass 1 - Data Extraction"
	@lualatex --interaction=batchmode --halt-on-error --output-directory=$(BUILD_DIR) src/main.tex
	@echo "Generating QR Codes"
	@$(PYTHON_BIN) $(ENGINE_DIR)/scripts/python/generate_qrcodes.py --manifest $(EXPORT_DIR)/qrcodes_manifest.json --outdir $(QR_DIR)
	@echo "Pass 2 - Layout"
	@lualatex --interaction=batchmode --halt-on-error --output-directory=$(BUILD_DIR) src/main.tex
	@echo "Pass 3 - TikZ"
	@lualatex --interaction=batchmode --halt-on-error --output-directory=$(BUILD_DIR) src/main.tex
	@mv $(BUILD_DIR)/main.pdf $(BUILD_DIR)/serra_do_cuo.pdf

validate:
	@$(PYTHON_BIN) scripts/check_assets.py --build $(BUILD_DIR) --pdf $(BUILD_DIR)/serra_do_cuo.pdf
	@echo "Validating logs..."
	@bash $(ENGINE_DIR)/scripts/parse_logs.sh $(BUILD_DIR)/main.log
	@echo "Validating fonts..."
	@bash $(ENGINE_DIR)/scripts/check_fonts.sh $(BUILD_DIR)/system_fonts.log
	@echo "Validating exports..."
	@bash $(ENGINE_DIR)/scripts/validate_exports.sh $(EXPORT_DIR)
	@test -s $(EXPORT_DIR)/list_alpha.txt && test -s $(EXPORT_DIR)/list_grade.txt

clean:
	@rm -rf $(BUILD_DIR)
