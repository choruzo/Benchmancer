# Auditoría multidimensional · versión derivada

Informe derivado de las exportaciones publicadas y de `scoring.json`. Los aciertos estrictos y [final.md](final.md) no cambian. «s/d» indica intentos sin evidencia suficiente: nunca cuentan como acierto ni como fallo. El techo hipotético no es una puntuación observada.

## Procedencia

| Configuración | Escalas | scores.jsonl (sha256) | Evidencia privada |
|---|---|---|---:|
| qwen4 low | scoring v1 · normalización v1 | `459cacad695cbcda` | 50/50 |
| qwen4 high | scoring v1 · normalización v1 | `459cacad695cbcda` | 50/50 |
| nemochonk-nano low | scoring v1 · normalización v1 | `07f7380720233e3f` | 50/50 |
| nemochonk-nano high | scoring v1 · normalización v1 | `07f7380720233e3f` | 50/50 |

## Dimensiones

Cada celda es aciertos sobre intentos decididos. La cobertura semántica incluye los s/d en el denominador aplicable.

| Configuración | Estricto | Semántica | Cobertura semántica | Formato | Flujo y evidencia | Herramientas | Parche válido | Entrega en plazo |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| qwen4 low | 41/50 | 45/50 | 50/50 | 15/15 | 15/15 | 15/15 | 30/35 | 45/50 |
| qwen4 high | 42/50 | 48/50 | 50/50 | 12/15 | 15/15 | 15/15 | 33/35 | 46/50 |
| nemochonk-nano low | 39/50 | 40/49 (+1 s/d) | 49/50 | 14/14 (+1 s/d) | 14/14 (+1 s/d) | 14/15 | 26/35 | 42/50 |
| nemochonk-nano high | 32/50 | 32/48 (+2 s/d) | 48/50 | 11/13 (+2 s/d) | 13/13 (+2 s/d) | 13/14 (+1 s/d) | 21/35 | 38/50 |

## Semántica por familia

| Familia | qwen4 low | qwen4 high | nemochonk-nano low | nemochonk-nano high |
|---|---:|---:|---:|---:|
| Bugs sencillos | 10/10 | 10/10 | 10/10 | 9/10 |
| Bugs en varios módulos | 9/10 | 9/10 | 6/10 | 6/10 |
| Funcionalidad | 7/10 | 9/10 | 7/10 | 5/10 |
| Refactorización y eficiencia | 4/5 | 5/5 | 3/5 | 1/5 |
| Planificación | 5/5 | 5/5 | 5/5 | 3/3 (+2 s/d) |
| Delegación | 5/5 | 5/5 | 5/5 | 3/5 |
| Asistencia | 5/5 | 5/5 | 4/4 (+1 s/d) | 5/5 |

## Motivos de fallo

Un intento puede tener varios motivos.

| Motivo | qwen4 low | qwen4 high | nemochonk-nano low | nemochonk-nano high |
|---|---:|---:|---:|---:|
| Respuesta envuelta en texto o bloque (`format_wrapped`) | 0 | 3 | 0 | 0 |
| Herramienta inexistente (`invalid_tool_name`) | 0 | 0 | 1 | 1 |
| Sin parche (`no_patch`) | 1 | 1 | 5 | 11 |
| Corte por longitud (`output_length`) | 0 | 0 | 0 | 1 |
| El parche falla pruebas (`patch_tests_failed`) | 4 | 1 | 4 | 3 |
| Sin presupuesto de llamadas (`request_budget`) | 4 | 3 | 0 | 0 |
| Esquema distinto del pedido (`schema_mismatch`) | 0 | 0 | 0 | 2 |
| Valores incorrectos (`semantic_mismatch`) | 0 | 0 | 0 | 2 |
| Fuera de plazo (`timeout`) | 1 | 1 | 8 | 11 |

## Casos auditados

Fallos estrictos de formato, herramientas, respuesta o plazo. La evidencia «retenida» procede de la reproducción de la traza privada original.

| Caso | Configuración | Veredicto estricto | Semántica | Formato | Herramientas | Parche | Presupuesto | Motivos | Evidencia |
|---|---|---|---|---|---|---|---|---|---|
| close-context | qwen4 low | request_budget | pass | not_applicable | not_applicable | pass | exceeded | request_budget | retained |
| collection-bounds | qwen4 low | timeout | pass | not_applicable | not_applicable | pass | exceeded | timeout | retained |
| command-suggestions | qwen4 low | request_budget | pass | not_applicable | not_applicable | pass | exceeded | request_budget | retained |
| completion-prefixes | qwen4 low | request_budget | fail | not_applicable | not_applicable | fail | exceeded | no_patch, request_budget | retained |
| pager-ownership | qwen4 low | request_budget | pass | not_applicable | not_applicable | pass | exceeded | request_budget | retained |
| close-context | qwen4 high | request_budget | pass | not_applicable | not_applicable | pass | exceeded | request_budget | retained |
| collection-bounds | qwen4 high | timeout | pass | not_applicable | not_applicable | pass | exceeded | timeout | retained |
| completion-prefixes | qwen4 high | request_budget | fail | not_applicable | not_applicable | fail | exceeded | no_patch, request_budget | retained |
| pager-ownership | qwen4 high | request_budget | pass | not_applicable | not_applicable | pass | exceeded | request_budget | retained |
| plan-paths | qwen4 high | invalid_json | pass | fail | pass | not_applicable | within | format_wrapped | retained |
| plan-slices | qwen4 high | invalid_json | pass | fail | pass | not_applicable | within | format_wrapped | retained |
| plan-table | qwen4 high | invalid_json | pass | fail | pass | not_applicable | within | format_wrapped | retained |
| close-context | nemochonk-nano low | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| collection-bounds | nemochonk-nano low | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| completion-prefixes | nemochonk-nano low | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| ellipsize | nemochonk-nano low | timeout | fail | not_applicable | not_applicable | fail | exceeded | patch_tests_failed, timeout | retained |
| help-decorator | nemochonk-nano low | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| help-metadata | nemochonk-nano low | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| negative-index | nemochonk-nano low | timeout | pass | not_applicable | not_applicable | pass | exceeded | timeout | retained |
| prompt-default | nemochonk-nano low | timeout | fail | not_applicable | not_applicable | fail | exceeded | patch_tests_failed, timeout | retained |
| support-split | nemochonk-nano low | invalid_tool | unknown | unknown | fail | not_applicable | within | invalid_tool_name | retained |
| barrel-list | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| close-context | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| collection-bounds | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| command-suggestions | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| completion-prefixes | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| delegate-copy | nemochonk-nano high | wrong_answer | fail | fail | pass | not_applicable | within | schema_mismatch, semantic_mismatch | retained |
| delegate-products | nemochonk-nano high | wrong_answer | fail | fail | pass | not_applicable | within | schema_mismatch, semantic_mismatch | retained |
| ellipsize | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | patch_tests_failed, timeout | retained |
| help-decorator | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| help-metadata | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| mean-window | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| peek-cache | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |
| plan-paths | nemochonk-nano high | invalid_tool | unknown | unknown | fail | not_applicable | within | invalid_tool_name | retained |
| plan-replace | nemochonk-nano high | length | unknown | unknown | unknown | not_applicable | exceeded | output_length | retained |
| prompt-default | nemochonk-nano high | timeout | fail | not_applicable | not_applicable | fail | exceeded | no_patch, timeout | retained |

## Observado frente a techo hipotético

El techo suma a los aciertos estrictos los intentos con semántica o parche correctos que fallaron solo por formato o por plazo. Sirve para dimensionar el efecto de la entrega, no como puntuación.

| Configuración | Estricto observado | Solo formato | Solo entrega | Techo hipotético |
|---|---:|---:|---:|---:|
| qwen4 low | 41/50 | 0 | 4 | 45/50 |
| qwen4 high | 42/50 | 3 | 3 | 48/50 |
| nemochonk-nano low | 39/50 | 0 | 1 | 40/50 |
| nemochonk-nano high | 32/50 | 0 | 0 | 32/50 |
