# Guia de Estilo de Mapas e Foto-Topos (Affinity -> SVG)

Este documento padroniza o desenho de plantas de setores (estilo Teju) e overlays de foto-topo para que `scripts/render_maps.py` injete automaticamente os **números sequenciais** e as **cores oficiais de grau** a partir de `data/zones/*.yaml` e `data/style_tokens.yaml`.

## 1. Onde salvar cada arquivo

- **Template mestre de elementos (Affinity Assets):** `assets/templates/sector_map_template.svg`
- **Plantas de setor (SVG leve, versionado no Git):** `assets/maps/<zona>/<setor>.svg` *(sempre alinhadas ao **Norte para cima**, com seta `N`)*
- **Overlays de foto-topo (SVG leve, versionado no Git):** `assets/topos/<zona>/<nome>_topo.svg` *(usar `preserveAspectRatio="xMidYMid meet"` e `viewBox` proporcional à foto para evitar crop)*
- **Fotos limpas de parede/ação (binário, DVC):** `fig/<arquivo>.jpg` (catalogadas em `data/media_manifest.yaml`)

## 2. Paleta padrão (espelhada em `data/style_tokens.yaml`)

| Elemento | Cor Hex | Estilo sugerido |
| :--- | :--- | :--- |
| Parede / contorno do bloco | `#231F20` | Traço contínuo grosso (`4–5 px`, pontas arredondadas) |
| Trilha principal | `#00AEEF` | Traço tracejado (`10, 8`) |
| Trilha de acesso ao setor | `#6BBF59` | Traço tracejado fino (`6, 6`) |
| Bloco / pedra solta | `#9FA4A8` | Preenchimento sólido sem borda |
| Árvore / vegetação | `#A3D39C` | Preenchimento suave |
| Erosão / atenção na base | `#8C4A2F` | Traço tracejado fino (`4, 4`) |
| Ícone de câmera (foto-topo) | `#EC008C` | Símbolo + 3 raios indicando o campo de visão |

As cores dos **badges de via** não precisam ser escolhidas no Affinity — o build substitui automaticamente pelo hex oficial do grau (`guide_cyan` até `guide_purple` / `guide_gray`).

## 3. Convenção de âncoras (compatível com Affinity Desktop e iPad)

### Badges de via (planta de setor ou foto-topo)
Crie um grupo (`Layer` no Affinity) contendo um retângulo (`<rect>`) e um texto (`<text>`) e nomeie o grupo como:

```text
badge__<route_id>
```

Exemplo: `badge__zb-muro-de-berlim`.

Alternativamente, basta colocar o texto literal `[[zb-muro-de-berlim]]` dentro do `<text>` de um grupo com `<rect>`: o script reconhece ambos os formatos e substitui:
1. o preenchimento (`fill`) do `<rect>` pela cor oficial do grau da via;
2. o texto pelo número sequencial atual da via (em branco, fonte `Barlow Condensed Bold`).

### Textos dinâmicos em legendas de foto-topo
Em qualquer elemento `<text>`, você pode usar:
- `[[num:<route_id>]]` $\to$ substituído pelo número atual da via;
- `[[name:<route_id>]]` $\to$ substituído pelo nome da via;
- `[[grade:<route_id>]]` $\to$ substituído pelo grau da via.

### Linhas tracejadas de foto-topo
Se nomear um caminho (`<path>` ou `<polyline>`) como `line__<route_id>`, o build também atualiza o `stroke` da linha para a cor oficial do grau da via (opcional — se preferir cor fixa de contraste sobre a rocha, use outro nome de camada).

## 4. Boas práticas ao exportar SVG no Affinity

1. **Presets de exportação:** `SVG (digital - high quality)` ou `SVG (for export)`.
2. **Manter texto editável:** **desmarcar** *"Export text as curves"* (senão o script não consegue atualizar o número da via!).
3. **Nomes de camadas:** deixar marcada a opção de exportar IDs/nomes de camadas (`Add line breaks` opcional, ajuda no `git diff`).
4. **Via nova sem pino ainda:** ao adicionar uma via no YAML (ex.: pelo celular), o build **não quebra** — apenas lista a via pendente em `build/maps/coverage_report.json` para você posicionar o badge quando abrir o Affinity.
