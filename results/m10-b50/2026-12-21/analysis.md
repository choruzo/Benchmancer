# Matriz de configuraciones · b50-gemma4-e4b-reasoning-kv

Plan `51d6a7cb051f` · 2 repeticiones · orden abba · semilla 2027 · bloques ejecutados 6/6

## Presupuesto controlado de tokens y peticiones (comparación de capacidad)

| Comparación | Tipo | A → B | Pares | Ambas bien | Solo A | Solo B | Ambas mal | Tasa A | Tasa B | Diferencia B − A [IC 95 %] | Casos discordantes A/B | McNemar p (casos) | Sin puntuar |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| reasoning | matched | base → no-reasoning | 88 | 78 | 6 | 2 | 2 | 95% | 91% | -5% [-14%, +5%] | 3/1 | 0.625 | 0 |
| kv-cache | matched | base → kv-q8 | 88 | 84 | 0 | 0 | 4 | 95% | 95% | +0% [+0%, +0%] | 0/0 | 1.000 | 0 |

- reasoning (base → no-reasoning): solo 4 casos discordantes; la prueba tiene muy poca potencia.
- reasoning: emparejada; solo varía reasoning. El resto de metadatos es conocido e idéntico.
- kv-cache (base → kv-q8): solo 0 casos discordantes; la prueba tiene muy poca potencia.
- kv-cache: emparejada; solo varía kv_cache. El resto de metadatos es conocido e idéntico.

## Incidencias

Las incidencias se registran por bloque y no excluyen resultados.

| Configuración | Incidencias | Pausas térmicas (s) | Temperatura máx. (°C) |
|---|---:|---:|---:|
| base | 0 | 0 | 72 |
| no-reasoning | 0 | 0 | 68 |
| kv-q8 | 0 | 0 | 70 |
