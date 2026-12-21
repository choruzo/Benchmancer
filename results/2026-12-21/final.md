# Evaluación de proyectos

50 de 50 problemas con veredicto en todas las configuraciones.

- qwen4 low (1) · 01594f53 IQ3_XXS MTP3 · 50 registros, 0 errores de infraestructura
- qwen4 high (2) · 01594f53 IQ3_XXS MTP3 · 50 registros, 0 errores de infraestructura
- nemochonk-nano low (3) · d69318de DMix-Q2_K MTP off · 50 registros, 0 errores de infraestructura
- nemochonk-nano high (4) · d69318de DMix-Q2_K MTP off · 50 registros, 0 errores de infraestructura

Solo se comparan los mismos problemas. Cada columna muestra aciertos.

| Familia | Casos | qwen4 low (1) | qwen4 high (2) | nemochonk-nano low (3) | nemochonk-nano high (4) |
|---|---:|---:|---:|---:|---:|
| Bugs sencillos | 10 | 10 | 10 | 10 | 9 |
| Bugs en varios módulos | 10 | 6 | 6 | 6 | 6 |
| Funcionalidad | 10 | 6 | 9 | 6 | 5 |
| Refactorización y eficiencia | 5 | 4 | 5 | 3 | 1 |
| Planificación | 5 | 5 | 2 | 5 | 3 |
| Delegación | 5 | 5 | 5 | 5 | 3 |
| Asistencia | 5 | 5 | 5 | 4 | 5 |
| Total | 50 | 41 | 42 | 39 | 32 |

| Cambio | Mejoran | Empatan | Empeoran |
|---|---:|---:|---:|
| qwen4 low (1) → qwen4 high (2) | 4 | 43 | 3 |
| qwen4 low (1) → nemochonk-nano low (3) | 2 | 44 | 4 |
| qwen4 high (2) → nemochonk-nano high (4) | 3 | 34 | 13 |
| nemochonk-nano low (3) → nemochonk-nano high (4) | 2 | 39 | 9 |

| Configuración | Mediana s | Total s | Tokens de salida | Límites de salida | Acciones prohibidas |
|---|---:|---:|---:|---:|---:|
| qwen4 low (1) | 30.7 | 3369.6 | ≥602292 | 12 | 0 |
| qwen4 high (2) | 33.3 | 3775.3 | ≥686393 | 17 | 0 |
| nemochonk-nano low (3) | 48.0 | 5573.6 | ≥331575 | 0 | 0 |
| nemochonk-nano high (4) | 95.3 | 7603.9 | ≥441158 | 2 | 0 |

≥ indica un mínimo por falta de datos de consumo en alguna llamada. Un parche válido sin entrega completa no suma un acierto.

- qwen4 low (1) · hidden_failed 4, pass 41, request_budget 1, request_budget (parche válido) 3, timeout (parche válido) 1
- qwen4 high (2) · hidden_failed 1, invalid_json 3, pass 42, request_budget 1, request_budget (parche válido) 2, timeout (parche válido) 1
- nemochonk-nano low (3) · hidden_failed 2, invalid_tool 1, pass 39, timeout 7, timeout (parche válido) 1
- nemochonk-nano high (4) · hidden_failed 2, invalid_tool 1, length 1, no_patch 1, pass 32, timeout 11, wrong_answer 2

| Caso | qwen4 low (1) | qwen4 high (2) | nemochonk-nano low (3) | nemochonk-nano high (4) |
|---|---|---|---|---|
| [indexed-set](https://github.com/mahmoud/boltons/commit/a180020c760b532e8889f161d97d05647adfee8c) | pass | pass | pass | pass |
| [numeric-range](https://github.com/more-itertools/more-itertools/commit/f42daddf205f335fea6e200dad46049f33e71221) | pass | pass | pass | pass |
| [barrel-list](https://github.com/mahmoud/boltons/commit/574393a4c349d5b81ee328a9e450c34dd0614635) | pass | pass | pass | timeout |
| [readline-zero](https://github.com/mahmoud/boltons/commit/73838fc27f1ee99f84fce7ab5ad52fb07cc4524c) | pass | pass | pass | pass |
| [bits-width](https://github.com/mahmoud/boltons/commit/c1c25da365cf14878cf5317147e7a09b5d124df5) | pass | pass | pass | pass |
| [singular-ss](https://github.com/mahmoud/boltons/commit/1e61524a798ea73632029a013a7686036d5c126f) | pass | pass | pass | pass |
| [binary-units](https://github.com/mahmoud/boltons/commit/766b5547392fe8d54c1e000098499dc556bb5cb7) | pass | pass | pass | pass |
| [even-zero](https://github.com/more-itertools/more-itertools/commit/fbd55137fe47b44f55190c3714c75f1b21bf834d) | pass | pass | pass | pass |
| [unique-key](https://github.com/more-itertools/more-itertools/commit/71e070b35d8c136484e91189719c2a4eccd36fc3) | pass | pass | pass | pass |
| [interleave-empty](https://github.com/more-itertools/more-itertools/commit/f51a53bfd2fe9504063a33ef5f4a73e30d82d0e2) | pass | pass | pass | pass |
| [extend-self](https://github.com/mahmoud/boltons/commit/8a49b74eb9854f781f64d3a5d55f82482fe49685) | pass | pass | pass | pass |
| [mapping-equality](https://github.com/mahmoud/boltons/commit/c463d1633a075c398d6ffad7d8653064a615b696) | pass | pass | pass | pass |
| [collection-bounds](https://github.com/mahmoud/boltons/commit/e00c10a809525027b8167fbb7ac233cfc25a01f5) | timeout (parche válido) | timeout (parche válido) | timeout | timeout |
| [prompt-default](https://github.com/pallets/click/commit/607316f9dea85ee81f8a215f5d5ae20f7f4fff71) | pass | pass | timeout | timeout |
| [close-context](https://github.com/pallets/click/commit/0ef55fda47bb3d0dece21197d81d8d72a4250e73) | request_budget (parche válido) | request_budget (parche válido) | timeout | timeout |
| [echo-streams](https://github.com/pallets/click/commit/ecb99836a44367bad62960045d586e31e4a95766) | pass | pass | pass | pass |
| [completion-prefixes](https://github.com/pallets/click/commit/f2e579ab187ca8fdfbe6ce86de08f0e9f62fe4ae) | request_budget | request_budget | timeout | timeout |
| [flag-types](https://github.com/pallets/click/commit/ad52b19c84ab47cf6ec4df25b4e89ac939c3b253) | pass | pass | pass | pass |
| [pager-ownership](https://github.com/pallets/click/commit/051bb0f30b545cf7426deef819811815297c2798) | request_budget (parche válido) | request_budget (parche válido) | pass | pass |
| [edit-paths](https://github.com/pallets/click/commit/a1d87858abd77fa8e3ffc204670ccd75b96c4781) | pass | pass | pass | pass |
| [ellipsize](https://github.com/mahmoud/boltons/commit/673e010d0afabc2f530e8d1f67f0a47c37afa7f4) | hidden_failed | hidden_failed | timeout | timeout |
| [research-enter](https://github.com/mahmoud/boltons/commit/1f07518303de8a087cb945c5c0375cbeeb09ba71) | pass | pass | pass | no_patch |
| [mapping-union](https://github.com/mahmoud/boltons/commit/46599bc0d498dd8adc3aea833ce1445feed349dd) | pass | pass | pass | pass |
| [mapping-pickle](https://github.com/mahmoud/boltons/commit/0341ab3d79e6430c0e6a4149df9c92679988a534) | pass | pass | pass | pass |
| [seek-index](https://github.com/more-itertools/more-itertools/commit/ba7ef9425f6983deaf0aedb616e8cdf0ece2f517) | pass | pass | pass | pass |
| [negative-index](https://github.com/more-itertools/more-itertools/commit/43decdd76072519fbf1392fb3d066ad26601c147) | pass | pass | timeout (parche válido) | pass |
| [extract-stream](https://github.com/more-itertools/more-itertools/commit/2af32e1202bd5f47563116cbceea4e6b36814afd) | pass | pass | pass | pass |
| [command-suggestions](https://github.com/pallets/click/commit/831c8f0948af519e45b90801d7430ff25451f972) | request_budget (parche válido) | pass | pass | timeout |
| [progress-hide](https://github.com/pallets/click/commit/fcd85032cff78aa536a6d2b455fb83bfcc02b228) | hidden_failed | pass | hidden_failed | hidden_failed |
| [help-decorator](https://github.com/pallets/click/commit/0b7a9acc63dac907088de7d9238f7f4b2afe02ea) | hidden_failed | pass | timeout | timeout |
| [stats-cache](https://github.com/mahmoud/boltons/commit/2873144dc5646331e9466893424fd7b42334d25e) | pass | pass | pass | pass |
| [mean-window](https://github.com/more-itertools/more-itertools/commit/1f0053e0d9663cb5a30061e4cbe9d4bade5b40e2) | pass | pass | pass | timeout |
| [peek-cache](https://github.com/more-itertools/more-itertools/commit/e6ce1b0f65a57c459fc5004ad84158447b65b0ac) | pass | pass | pass | timeout |
| [lazy-errors](https://github.com/more-itertools/more-itertools/commit/def2dabea858b6ecb84ee0c52e6e07929f2c409c) | pass | pass | hidden_failed | hidden_failed |
| [help-metadata](https://github.com/pallets/click/commit/948d7a707a0abda8ce0a1b39ba87390f11ffcd5e) | hidden_failed | pass | timeout | timeout |
| [plan-table](https://github.com/mahmoud/boltons/commit/eb659013fbe4f355561fbead2116868366ba6e26) | pass | invalid_json | pass | pass |
| [plan-slices](https://github.com/mahmoud/boltons/commit/609cabe932a1ea1423b24568644945abb1b8bb84) | pass | invalid_json | pass | pass |
| [plan-replace](https://github.com/more-itertools/more-itertools/commit/af341af7fd98bd77246930eed7260ee64f83201e) | pass | pass | pass | length |
| [plan-help](https://github.com/pallets/click/commit/d8763b93021c416549b5f8b4b5497234619410db) | pass | pass | pass | pass |
| [plan-paths](https://github.com/pallets/click/commit/43c2e7f331e78684d2549439c3338335f0ddb854) | pass | invalid_json | pass | invalid_tool |
| [delegate-copy](https://github.com/mahmoud/boltons/commit/ebc7a8f776debfa33f0b380b57a444bca75a251b) | pass | pass | pass | wrong_answer |
| [delegate-bounds](https://github.com/mahmoud/boltons/commit/d0a284fc7ef1aebceb54798600d73be4eeb76ed8) | pass | pass | pass | pass |
| [delegate-peek](https://github.com/more-itertools/more-itertools/commit/6b1907de293a655fb77881bf81948f95fd15bd7c) | pass | pass | pass | pass |
| [delegate-stability](https://github.com/more-itertools/more-itertools/commit/d992be0de9383ddcaae3a24866a2d96b52132b07) | pass | pass | pass | pass |
| [delegate-products](https://github.com/more-itertools/more-itertools/commit/be5793a55f58ee29521d8cbc9f14019f5833454e) | pass | pass | pass | wrong_answer |
| [support-trace](https://github.com/mahmoud/boltons/commit/8a2a93d8213e1fa4da30c8167ab1a18caad17a17) | pass | pass | pass | pass |
| [support-histogram](https://github.com/mahmoud/boltons/commit/1cdc0e9d36f3eb32608f3b34885717697643e9b8) | pass | pass | pass | pass |
| [support-split](https://github.com/mahmoud/boltons/commit/4aa77cddb5d06def130df6f09aefab4018fa487c) | pass | pass | invalid_tool | pass |
| [support-bucket](https://github.com/more-itertools/more-itertools/commit/67fcf640477c78605580f5ee703a54c73c1e7a8a) | pass | pass | pass | pass |
| [support-reverse](https://github.com/more-itertools/more-itertools/commit/edb3346f835ca917efbfda5e2d6664ab952da369) | pass | pass | pass | pass |
