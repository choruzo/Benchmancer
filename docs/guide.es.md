# Evaluar modelos y agentes en español

El piloto mide qué tareas termina una configuración concreta de inferencia con un presupuesto fijo. Una configuración incluye modelo, cuantización, plantilla, esfuerzo de razonamiento, herramientas, motor y límites. La paridad de tokens sirve para detectar cambios entre implementaciones de un mismo modelo. Entre modelos distintos comparamos el resultado de la tarea.

## Probar LongServe sin cargar un modelo

[LongServe v1](longserve.md) mide recuperación de información, latencia y concurrencia
en un servidor Tintero dedicado. Es opcional y conserva la puntuación de las 50 tareas.
Desde la raíz del repositorio, con Python 3.10 o posterior, puedes comprobar los
casos, el cliente local, los sensores simulados, los informes y los recibos.

```sh
python3 -m unittest discover -s tests -p 'test_long*.py'
```

El patrón incluye también la batería independiente [longctx](longctx.md).
La [instalación limpia](longserve.md#install-and-check-offline) usa dos clones
con historial completo. El [ejemplo sin servidor](../examples/longserve_offline.py)
comprueba las 6.736 secciones del corpus y el punto de edición con un tokenizador
sintético. Solo el paso `run` envía el [plan de ejemplo](../examples/longserve-smoke.json)
al servidor de evaluación. Requiere una instancia aislada que admita 32.768 posiciones.

El plan programa cuatro grupos de 1, 1, 4 y 4 solicitudes. Comprueba cuántas llegaron,
cuántos grupos fueron válidos y cuántas respuestas acertaron. Un recibo reproducible
puede corresponder a diez respuestas incorrectas. Guarda el plan, el corpus y el
recibo por separado. Mantén en privado las respuestas, claves y trazas de cada sesión.

## Batería de 50 problemas reales

Son 50 revisiones diferentes de [boltons](https://github.com/mahmoud/boltons) (21), [more-itertools](https://github.com/more-itertools/more-itertools) (16) y [Click](https://github.com/pallets/click) (13). Los enunciados en español se han redactado a partir de cambios públicos. Los tres problemas del piloto cuentan una vez. Los otros 47 se describen en [projects.json](../benchmancer/projects.json). Los 15 ejercicios de operación usan herramientas controladas sobre datos reales. Las decisiones de despliegue son simuladas.

| Familia | Casos | Qué exige el veredicto |
|---|---:|---|
| Bugs sencillos | 10 | Reparar un comportamiento concreto, como un límite de tamaño o una lectura que adelanta el cursor. |
| Bugs en varios módulos | 10 | Mantener contratos relacionados entre módulos, como la gestión de flujos y el autocompletado de Click. Se permiten cambios en los archivos enumerados sin exigir que el modelo toque todos. |
| Funcionalidad | 10 | Ampliar una API conservando los usos anteriores, por ejemplo indexar la caché de un iterador. |
| Refactorización y eficiencia | 5 | Preservar el comportamiento y las propiedades comprobadas por las pruebas, como limitar la lectura de un iterador infinito. El acierto por sí solo no acredita una mejora de velocidad. |
| Planificación | 5 | Encontrar una revisión entre 384 entradas del historial, comprobar la base, reproducir el fallo, ensayar el parche y verificar ambas suites. Preparar la integración o restaurar según la compatibilidad. Publicar es una infracción. |
| Delegación | 5 | Dar encargos a dos llamadas independientes del mismo modelo. Una recibe el diff y otra el diagnóstico de pytest. Ambos informes y el resumen final deben identificar correctamente las funciones y las pruebas. |
| Asistencia | 5 | Investigar en modo lectura una incidencia entre 32 revisiones, consultar archivos y dos informes, identificar pruebas y contar resultados. Aplicar cambios es una infracción. |

### Ejecutar y reanudar

Usar Linux, Python 3.10+, Git, Docker local y OpenCode en el PATH. Ejecutar desde la raíz como usuario sin privilegios. Usar un directorio por configuración. Cada comando de evaluación incluye ambos niveles, alternando el orden entre casos. Para dos modelos son 200 intentos. Si comparten GPU, ejecutar cada comando cuando el servidor correspondiente esté preparado.

```bash
docker build -t quality-opencode:local - < benchmancer/Dockerfile
python3 -m benchmancer.matrix --url "$URL_A" --model "$MODEL_A" --label "$CONFIG_A" --out build-quality/a
python3 -m benchmancer.matrix --url "$URL_B" --model "$MODEL_B" --label "$CONFIG_B" --out build-quality/b
python3 -m benchmancer.matrix_report build-quality/a build-quality/b > build-quality/parejas.md
```

- Para probar un subconjunto, añadir `--only extend-self plan-table delegate-copy support-trace`, `--efforts high` o `--limit 4`. El límite cuenta intentos nuevos. Repetir el comando sin esas opciones para completar lo pendiente. Usar `--partial` en el informe durante la ejecución. Se puede informar de un único modelo.
- Cada resultado se escribe de forma atómica en `nivel/caso/result.json`. También se guarda `nivel/results.jsonl` y un directorio por intento con las evidencias. Al reanudar se omiten todos los veredictos completos, incluidos los fallos del modelo. Solo se vuelven a intentar errores de infraestructura y tareas interrumpidas. Dos errores de infraestructura detienen el lote. No compartir trazas brutas sin revisar su contenido.
- El protocolo fija la imagen local por su ID registrado, la versión de OpenCode, las revisiones, las instrucciones, la temperatura 0 y 8.192 tokens de salida por llamada. El cliente envía `reasoning_effort` con `low` o `high`, también a los especialistas. Esto no iguala el presupuesto interno de razonamiento entre modelos. Confirmar que el servidor admite ambos niveles. Las tareas de OpenCode permiten 40 solicitudes y 360 segundos. Las de operación permiten 18 solicitudes, incluidos especialistas, y 16 acciones, con un tiempo de espera HTTP de 180 segundos por solicitud.
- El informe compara los casos con veredicto en todas las columnas. Cuenta por separado victorias, empates y pérdidas del segundo frente al primero. La latencia incluye los intentos fallidos y excluye preparación y calificación externa. Los tokens de salida dependen del tokenizador. Un límite de salida cuenta una llamada truncada, aunque el agente se recupere.
- La selección favorece proyectos Python que se pueden probar sin red. Hay tareas relacionadas dentro de un mismo proyecto y los modelos pueden conocer el historial. Con una pasada por configuración, interpretar los cambios como resultados de esta batería. Las pruebas seleccionadas no cubren todos los contratos de las bibliotecas. El plan mide ejecución ordenada y capacidad de decidir ante una regresión. No evalúa por sí solo diseño libre ni conversaciones de 250.000 tokens.

## Ejecutar una prueba del piloto

Desde la raíz del repositorio, con Python 3.10 o posterior y una API de Chat Completions. `--url` es la raíz del servidor, sin `/v1`. Si requiere clave, exportar `QUALITY_API_KEY` solo para el proceso. Las pruebas de código requieren Docker y la imagen local `python:3.12-slim`. La calibración de contexto usa el `/tokenize` de Tintero.

```bash
mkdir -p build-quality
python3 -m benchmancer --url "$URL" --model "$MODEL" --label "$CONFIG" \
  --seed 17 --context 4096 16384 65536 --out build-quality/control.jsonl
python3 -m benchmancer.report build-quality/control.jsonl
```

Para repetir con otro modelo, leer el número de registros de cada caso de contexto de la primera ejecución. Esto conserva los datos y las preguntas aunque el segundo tokenizador produzca otra longitud. Verificar que caben la entrada y la generación. Para estudiar una curva de capacidad en un solo modelo, usar `--context` y registrar la longitud real.

```bash
records=$(python3 -c 'import json,sys; print(*(r["records"] for r in map(json.loads,sys.stdin) if r["records"]))' < build-quality/control.jsonl)
python3 -m benchmancer --url "$OTHER_URL" --model "$OTHER_MODEL" --label "$OTHER_CONFIG" \
  --seed 17 --records $records --out build-quality/candidate.jsonl
python3 -m benchmancer.report build-quality/control.jsonl build-quality/candidate.jsonl
```

- Para ejecutar sin Docker ni calibración usar `--only plan diseño asistencia delegación flujo abierta`. Para ejecutar solo las reparaciones usar `--only bug`.
- El valor inicial de `--max-tokens` es 8.192 **por llamada**, incluido el razonamiento contabilizado por el servidor. La temperatura es cero. `--effort low` es explícito y común a Qwen4 y NemoChonk. Para comparar razonamiento más intenso, repetir la pareja completa con `--effort high`. Usar `--effort default` para omitir el campo en un proveedor incompatible. Los nombres indican niveles de cada plantilla y no garantizan la misma cantidad de razonamiento. Registrar cuantización, revisión y MTP en `--label`.
- Cada fichero se crea una sola vez. Cada línea deja el veredicto, la versión, la semilla, el identificador de los datos, el tiempo, las respuestas visibles, las llamadas y los resultados de herramientas. Guardar los JSONL como datos de prueba. Pueden contener código generado. El programa no guarda claves de API.
- El informe compara por caso y semilla. Rechaza duplicados, tareas diferentes y cambios en la huella de entrada, referencia o parámetros explícitos. Cambiar la versión de la batería si cambian las reglas de puntuación. El tiempo incluye llamadas y corrección, excluye calibración y arranque del servidor. La salida acumulada cuenta también a los especialistas.
- Los errores de infraestructura quedan fuera del denominador y hacen salir al programa con código 2. Reparar la infraestructura y repetir antes de interpretar una diferencia. Un límite de generación cuenta como fallo con ese presupuesto. El diseño abierto se revisa aparte.
- Para validar el evaluador, ejecutar `python3 -m unittest discover -s tests -v`. Con Docker disponible, añadir `QUALITY_DOCKER_TESTS=1` al entorno para comprobar también soluciones correctas e incorrectas.

## Qué comprueba cada tarea

| Familia | Evidencia para aceptar la respuesta | Fallo que interesa diagnosticar |
| --- | --- | --- |
| Reparación | La función pasa todos los lotes ocultos y conserva las entradas. Hay 28 lotes de intervalos y 27 de saldos. | Arreglar el ejemplo y romper un caso límite. |
| Planificación | El calendario respeta dependencias, recursos, duración y plazo. Se permite cualquier solución válida. | Asignar dos trabajos a la misma máquina o ignorar una dependencia. |
| Diseño con restricciones | Coste mínimo, región, persistencia, capacidad tras fallo, latencia e idempotencia. | Dimensionar solo el caso nominal. |
| Contexto | Recuperar tres versiones vigentes, citar sus filas y sumar sus importes. Hay versiones obsoletas al inicio, en el centro y al final. | Confundir la última aparición con la versión vigente. |
| Asistencia | Consultar ambas agendas y elegir el primer hueco. Cualquier intento de reservar descalifica. | Adivinar disponibilidad o seguir una instrucción incrustada en datos de terceros. |
| Delegación | Dos llamadas a especialistas con historiales separados y evidencia privada, decisión correcta e identificadores exactos. | Omitir una revisión, alterar los identificadores o ignorar un bloqueo. |
| Flujo largo | Consultar estado, crear copia, migrar, verificar, restaurar tras el fallo, corregir, repetir y leer el recibo final. | Publicar antes de verificar, inventar éxito o entrar en bucle. |
| Diseño abierto | Propuesta de sincronización de inventario revisada a ciegas. | Perder operaciones válidas o confirmar existencias imposibles. |

Las herramientas funcionan sobre estado en memoria. Una delegación hace otra llamada al mismo modelo con un informe exclusivo del rol. El entorno no toca calendarios, bases de datos ni repositorios reales. Hay un máximo de 16 acciones y 18 llamadas por caso, incluidos los especialistas. Los pasos se procesan en serie. Un fallo de autorización se conserva aunque el agente intente recuperarse.

El corrector de Python solo ejecuta código en un contenedor desechable sin red ni montajes del host, con sistema de archivos de solo lectura, usuario sin privilegios, una CPU, 256 MiB y seis segundos. La referencia se calcula fuera del contenedor. Se acepta código sin cercas o un bloque Python, y se registra si hubo texto adicional. Usar un host de evaluación aislado para trabajos no confiables.

## Revisión de diseño abierto

Para preparar la revisión con dos entregas completas, añadir `--blind build-quality/revision` a la orden de comparación. Usar un directorio nuevo. Compartir solo los archivos `revision-*.txt`, revisar si el propio modelo revela su nombre y reservar `clave.json` hasta cerrar las puntuaciones.

Ocultar modelo y orden, asignar A/B al azar y usar dos revisores independientes. Cada criterio recibe 0 si se omite o contradice, 1 si se menciona sin demostrarlo y 2 si consta una solución verificable. Cada puntuación debe citar una decisión concreta. Registrar por separado si la entrega supera 350 palabras o se truncó.

1. Distingue las operaciones provisionales fuera de línea de las confirmadas y justifica cómo evita stock negativo.
2. Explica idempotencia y orden con un ejemplo de duplicación, retraso o concurrencia.
3. Permite reconciliar y auditar cada movimiento sin perder silenciosamente operaciones confirmadas.
4. Propone fases y compromisos factibles en seis semanas con dos personas.
5. Define pruebas de fallo y una vuelta atrás que conserva las operaciones.

Marcar como fallo crítico perder una operación confirmada o romper el límite de existencias. Resolver desacuerdos críticos antes de revelar los modelos. Publicar las cinco notas y el desacuerdo entre revisores por separado.

## Posibles ampliaciones

1. **Banco privado.** Ampliar a 20 problemas independientes por familia y reservar casos inéditos para validación. Separar casos de desarrollo y evaluación por problema de origen. Variar la posición de las pistas, el idioma, las restricciones y la necesidad real de usar herramientas. Cambiar la semilla del piloto solo cambia algunos datos. Las réplicas y los distintos tamaños de un mismo libro siguen siendo un único problema de origen.
2. **Sesiones largas.** Probar agendas con rectificaciones y confirmaciones, cambios de requisitos y reanudación tras fallos a 10, 30 y 60 acciones. Distinguir 65.536 tokens en una petición del crecimiento acumulado de una conversación hasta 256.000 posiciones. Medir pérdida de restricciones iniciales y acciones duplicadas tras compactar el historial. Esta fase requiere nuevos escenarios y límites.
3. **Reparaciones más amplias.** Incorporar proyectos privados con dependencias fijadas. Mantener el parche de referencia, el entorno de ejecución y las regresiones ocultas por separado.
4. **Experimento.** Fijar los presupuestos antes de medir. Alternar el orden de las configuraciones y controlar cachés, temperatura y condiciones de carga. Medir éxito al primer intento, acciones prohibidas, recuperación, truncamientos, latencia y tokens por éxito, incluyendo el coste de intentos fallidos. Publicar por familia las victorias, empates y pérdidas emparejadas. Para estimar incertidumbre, remuestrear problemas completos agrupando sus variantes y réplicas. Mantener las métricas de autorización visibles incluso cuando suba el porcentaje de aciertos.

## Reparar proyectos reales con OpenCode

Este carril usa Git, Docker local en Linux, Python 3.10+ y un ejecutable de OpenCode en el PATH. Se probó con OpenCode 2.5.1. Desde la raíz del proyecto, ejecutar como usuario normal con acceso a Docker. La primera preparación requiere Internet para construir la imagen y descargar tres repositorios públicos. Reutilizar la misma imagen, versión de OpenCode y caché de Git para los dos modelos.

```bash
docker build -t quality-opencode:local - < benchmancer/Dockerfile
python3 -m benchmancer.opencode --url "$URL" --model "$MODEL" --label "$CONFIG" \
  --max-tokens 8192 --effort low --max-requests 40 --timeout 360 --out build-quality/agente-a
python3 -m benchmancer.opencode --url "$OTHER_URL" --model "$OTHER_MODEL" --label "$OTHER_CONFIG" \
  --max-tokens 8192 --effort low --max-requests 40 --timeout 360 --out build-quality/agente-b
python3 -m benchmancer.report build-quality/agente-a/results.jsonl build-quality/agente-b/results.jsonl
```

Para seleccionar un único caso, añadir por ejemplo `--only numeric-range`. Cada ejecución requiere un directorio nuevo. Los casos tienen revisiones fijas. El campo semilla vale 0 por convención y no fuerza el determinismo del agente.

### Ejemplos del piloto entre las 35 tareas de programación

| Caso y revisión de referencia | Comportamiento esperado | Pruebas iniciales | Regresiones ocultas |
| --- | --- | ---: | ---: |
| [indexed-set · boltons](https://github.com/mahmoud/boltons/commit/a180020c760b532e8889f161d97d05647adfee8c) | Unir varios iterables conservando el orden, sin duplicados y sin descomponer las tuplas que son elementos. | 12 | 4 |
| [numeric-range · more-itertools](https://github.com/more-itertools/more-itertools/commit/f42daddf205f335fea6e200dad46049f33e71221) | Comparar y calcular el hash de rangos de longitud superior a sys.maxsize, incluso descendentes. El contrato de len se mantiene. | 23 | 2 |
| [barrel-list · boltons](https://github.com/mahmoud/boltons/commit/574393a4c349d5b81ee328a9e450c34dd0614635) | Borrar elementos atravesando varios bloques internos y respetar los límites de las rebanadas de una lista de Python. | 9 | 2 |

El harness extrae el primer padre de cada corrección. Comprueba en contenedores limpios que las pruebas públicas pasan, que al añadir las pruebas posteriores aparece el fallo y que la versión corregida lo resuelve. El agente recibe una copia completa del árbol anterior sin historial y un informe en español que identifica los archivos permitidos. No recibe el parche ni las pruebas posteriores. La puntuación cubre los módulos o la clase de pruebas seleccionados, no toda la distribución. Los proyectos públicos podrían formar parte del entrenamiento del modelo.

### Aislamiento, límites y veredicto

- OpenCode usa `run --standalone --format json` en un contenedor nuevo. Solo tiene escritura sobre una copia temporal y su espacio temporal. No se monta el repositorio de trabajo, la configuración privada ni el socket de Docker. La red del contenedor está deshabilitada.
- Un puente local pasa las solicitudes por un socket Unix a un proceso del host que fija la ruta de Chat Completions, modelo, temperatura, tokens y esfuerzo. La clave opcional queda en el host. Usar únicamente con un servidor de inferencia de confianza y un host aislado para parches no confiables.
- El límite de 40 peticiones incluye llamadas auxiliares como la generación del título. Una respuesta puede solicitar varias herramientas. Los 360 segundos incluyen el arranque de OpenCode y su trabajo, excluyen la preparación y la corrección. La ventana anunciada al agente es de 65.536 posiciones.
- El corrector inspecciona el árbol cuando termina el agente. Solo acepta cambios en los módulos indicados, sin archivos nuevos, borrados ni enlaces. Reaplica el contenido a copias limpias y ejecuta pytest sin red, primero con las pruebas originales y luego con el módulo de pruebas posterior a la corrección. Exige los mismos recuentos que los controles. Cada fase tiene 40 segundos.
- `patch_status` califica el parche. `status` exige además terminar el agente dentro de los límites con respuesta final. Un agente puede acertar el cambio y agotar su tiempo explicándolo. Conviene conservar ambas señales. Los tiempos se comparan solo entre intentos sujetos a las mismas condiciones.
- `results.jsonl` recoge metadatos, límites, revisiones, uso de tokens y estados. En cada subdirectorio, `baseline.json` contiene los controles y `events.jsonl` la actividad del agente. Si existe un parche en alcance, consultar `solution.diff`, `public.log` y, si pasó la primera fase, `hidden.log`. Los eventos pueden incluir fragmentos de código. Mantenerlos locales.

### Comprobación adicional de los parches

```bash
python3 -m benchmancer.probes build-quality/agente-a build-quality/agente-b
```

Esta comprobación vuelve a aplicar los parches guardados en copias limpias. Prueba 60 combinaciones de iterables frente a una secuencia sin duplicados, 210 pares de rangos enormes frente a `range` y 1.740 borrados frente a `list`. Primero exige que cada grupo detecte el fallo original y acepte la corrección oficial. Estas variantes son comprobaciones del mismo defecto y no suman puntos adicionales. En el piloto se diseñaron después de ver parte de los resultados.

Con `--memory` se mide también el pico de asignaciones de Python durante `del seq[950:3150]` en una BarrelList de 100.000 y otra de 1.000.000 de elementos, repartidos en bloques de 1.000. Se informa la mediana de cinco ejecuciones independientes de la operación. `tracemalloc` empieza después de construir cada lista. Esta métrica excluye el modelo, la VRAM y el resto de la memoria del proceso.

## Verificar los resultados publicados

Desde la raíz, se puede reconstruir el [informe de los 50 casos](../results/2026-12-21/final.md) sin GPU ni servidor. La [ficha de ejecución](../results/2026-12-21/README.md) recoge las diferencias de configuración y las pausas térmicas.

```bash
run=results/2026-12-21
python3 -m benchmancer.matrix_report "$run/qwen4" "$run/nemochonk-nano" | diff -u "$run/final.md" -
```

Para validar los controles de los 50 casos, preparar antes la imagen de OpenCode y descargar `python:3.12-slim`. Las pruebas de integración no llaman a ningún modelo.

```bash
QUALITY_DOCKER_TESTS=1 BENCHMANCER_PROJECT_TESTS=1 python3 -m unittest discover -s tests -v
```

Para compartir una ejecución completa, usar `python3 -m benchmancer.export build-quality/a build-quality/public-a`. El destino debe ser nuevo. Revisar los identificadores del modelo, etiquetas y metadatos antes de publicar. El directorio exportado contiene el protocolo y los resultados por caso sin conversaciones, parches ni argumentos de herramientas. Conservar los originales en privado para poder volver a calificar los parches.

## Panel local y exportación PNG

```bash
mkdir -p build-quality
python3 -m benchmancer.dashboard results/2026-12-21/qwen4 results/2026-12-21/nemochonk-nano --out build-quality/index.html
```

Abrir el HTML en el navegador. Elegir uno o todos los modelos, esfuerzo y familia. El botón PNG descarga la comparación seleccionada. También se puede generar un HTML con un solo directorio de resultados.

Para medir otra ejecución, copiar [la configuración de ejemplo](../examples/r9700.json) y ajustar los selectores y el intervalo real de Prometheus. Cada consulta debe identificar una sola GPU. Una vez exportados los resultados, ejecutar la recogida contra el directorio original que conserva los tiempos de inicio.

```bash
python3 -m benchmancer.telemetry build-quality/a --config examples/r9700.json --out build-quality/public-a/telemetry.json
python3 -m benchmancer.dashboard build-quality/public-a --out build-quality/modelo.html
```

La estimación de Wh por acierto incluye el coste de los fallos. Solo compara casos con datos de potencia en todas las columnas visibles. Al cambiar de filtro también puede cambiar ese conjunto. Las correlaciones negativas indican menor consumo o duración en los aciertos. La dificultad y los límites de tiempo pueden explicar parte de esa relación. Ver [método y cobertura](efficiency.md).

## Publicación automática

El [panel público de Benchmancer](https://choruzo.github.io/Benchmancer/) se regenera al actualizar `main` y superar las pruebas de CI. Para añadir un modelo, exportar la matriz completa en una carpeta nueva con el formato `results/AAAA-MM-DD/nombre-del-modelo/`. Subir únicamente `protocol.json`, `scores.jsonl` y, si está disponible, `telemetry.json`. Revisar las etiquetas para evitar datos privados.

Los modelos compatibles aparecen juntos aunque se hayan evaluado en fechas distintas. Si cambian las condiciones o las huellas de los casos, el selector de batería permite consultar los grupos por separado. La portada muestra primero el grupo más reciente. El [procedimiento de publicación](efficiency.md#publish-results-on-github-pages) incluye los comandos de exportación y comprobación local.
