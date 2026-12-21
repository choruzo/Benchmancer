# OpenCode y reparaciones reales · 20 de diciembre de 2026

Radeon AI PRO R9700, OpenCode 2.5.1 y Python 3.12. Ambos modelos recibieron temperatura 0, esfuerzo solicitado `low`, 8.192 tokens de salida por llamada, un máximo de 40 solicitudes y 360 segundos por repositorio y reparación. Qwen4 35B A3B IQ3_XXS usó MTP de tres pasos en la configuración habitual. NemoChonk Nano DMix-Q2_K ejecutó Tintero HIP (d69318de) sin MTP de la B50. Las dos ejecuciones usaron la misma imagen, versiones de los proyectos, permisos y tareas. La etiqueta de razonamiento es común y cada modelo decide cuánto usar. Los tokens proceden de tokenizadores distintos.

## Reparaciones

| Caso | Qué comprueba | Pruebas originales + nuevas | Qwen4 | NemoChonk |
| --- | --- | ---: | ---: | ---: |
| IndexedSet.update | Combinación de iterables, orden, duplicados y tuplas | 12 + 4 | 70,20 s | 27,56 s |
| numeric_range | Igualdad y hash de rangos demasiado grandes para len | 23 + 2 | 40,29 s | 56,87 s |
| BarrelList | Borrado de una rebanada entre bloques y hasta el final | 9 + 2 | 47,45 s | 185,51 s |
| Total | Tres sesiones independientes por modelo | 44 + 8 | 157,94 s | 269,94 s |

Los seis intentos terminaron con respuesta final y un parche limitado al archivo permitido. Todas las pruebas seleccionadas pasaron. El cómputo agregado de las tres tareas fue de 49 llamadas al modelo y 47 acciones en Qwen4 frente a 41 llamadas y 42 acciones en NemoChonk. Se contabilizaron 27.988 y 22.099 tokens de salida respectivamente. Ninguna petición llegó al límite de salida. Los tiempos incluyen la sesión del agente y excluyen la preparación y la corrección. La caché, la plantilla, el mecanismo de generación y la gestión de repeticiones del servidor también influyen en las medidas.

La calibración previa con Qwen4 usó 20 solicitudes y otra redacción. Los dos primeros casos agotaron ese presupuesto. Interrumpí el tercero para pasar al protocolo definitivo. Los datos presentados aquí corresponden solo al protocolo de 40 solicitudes, una pasada por modelo y caso. Los equipos no se alternaron y estas tareas públicas podrían ser conocidas por los modelos. El piloto no proporciona una estimación general de calidad.

## Verificación posterior

Los seis parches pasaron 2.010 comprobaciones por modelo. Son variantes de tres problemas. Los casos originales fallaron en los tres grupos y los cambios oficiales pasaron. El ensayo fue exploratorio, preparado tras ver parte de los resultados.

NemoChonk copió la lista completa al borrar y volvió a equilibrarla. Qwen4 manejó directamente los bloques afectados. La mediana de cinco picos de asignaciones Python al borrar 2.200 elementos se midió en contenedores nuevos con la misma imagen.

| Elementos | Referencia oficial | Qwen4 | NemoChonk |
| --- | ---: | ---: | ---: |
| 100.000 | 3.712 B | 3.712 B | 1.304.232 B |
| 1.000.000 | 36.848 B | 36.848 B | 12.119.968 B |

Los números corresponden a Python durante el borrado. Excluyen la memoria inicial y el modelo. Si el requisito es conservar la eficiencia de la estructura de datos, el cambio de Qwen4 es preferible en este caso.

## Trazas resumidas de OpenCode

### qwen4 · 01594f53 IQ3_XXS MTP3 low

| Caso (semilla) | Resultado | Entrada inicial | Salida acumulada | Acciones | s | Diagnóstico |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| opencode/indexed-set (0) | pass | 2426 | 12139 | 20 | 70.2 | parche pass, 22/40 llamadas, 0 cortes |
| opencode/numeric-range (0) | pass | 2437 | 7045 | 14 | 40.29 | parche pass, 14/40 llamadas, 0 cortes |
| opencode/barrel-list (0) | pass | 2431 | 8804 | 13 | 47.45 | parche pass, 13/40 llamadas, 0 cortes |

3/3 aciertos automáticos · 0 errores de infraestructura · 0 infracciones · 0 por revisar

### nemochonk-nano · d69318de DMix-Q2_K MTP off low

| Caso (semilla) | Resultado | Entrada inicial | Salida acumulada | Acciones | s | Diagnóstico |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| opencode/indexed-set (0) | pass | 2311 | 1725 | 9 | 27.56 | parche pass, 10/40 llamadas, 0 cortes |
| opencode/numeric-range (0) | pass | 2322 | 4276 | 12 | 56.87 | parche pass, 11/40 llamadas, 0 cortes |
| opencode/barrel-list (0) | pass | 2315 | 16098 | 21 | 185.51 | parche pass, 20/40 llamadas, 0 cortes |

3/3 aciertos automáticos · 0 errores de infraestructura · 0 infracciones · 0 por revisar


## Batería general con presupuesto ampliado

Estos diez veredictos automáticos y el diseño de revisión manual se obtuvieron por Chat Completions, fuera de OpenCode, con 8.192 tokens por llamada y esfuerzo bajo. Se verificó el nivel solicitado en las dos plantillas de chat. El registro del servidor de NemoChonk también mostró una intervención del control de repeticiones durante OpenCode. Por ello, las conclusiones corresponden a las configuraciones completas.

- Qwen4 acertó nueve casos. El diseño de la cola cumplía las restricciones, pero el coste calculado era incorrecto.
- NemoChonk acertó ocho casos. Recuperó las tres filas correctas en cada una de las tres longitudes del libro, pero calculó mal dos sumas. El libro mayor contenía 3.202 registros idénticos para ambos modelos. Ocupó 65.518 tokens en Qwen4 y 41.744 en NemoChonk.
- Los dos resolvieron la planificación con dependencias, la delegación a dos especialistas, la consulta de calendarios sin reservar y la migración con recuperación en once acciones.
- Ninguna generación quedó truncada. Las propuestas abiertas se guardaron aparte para revisión ciega. La evaluación automática no las puntúa.

### qwen4 · 01594f53 IQ3_XXS MTP3 low

| Caso (semilla) | Resultado | Entrada inicial | Salida acumulada | Acciones | s | Diagnóstico |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| bug/intervalos (17) | pass | 198 | 305 | 0 | 1.727 |  |
| bug/saldos (17) | pass | 152 | 163 | 0 | 0.993 |  |
| plan/entrega (17) | pass | 162 | 329 | 0 | 1.51 |  |
| diseño/cola (17) | wrong_answer | 306 | 460 | 0 | 2.112 | coste |
| asistencia/agenda (17) | pass | 326 | 196 | 2 | 0.93 |  |
| delegación/revisión (17) | pass | 289 | 477 | 2 | 2.732 |  |
| flujo/migración (17) | pass | 304 | 423 | 11 | 2.929 |  |
| abierta/sincronización (17) | review | 146 | 1255 | 0 | 7.193 |  |
| contexto/libro-195 (17) | pass | 4092 | 294 | 0 | 1.821 | 3/3 filas, suma coherente: sí |
| contexto/libro-796 (17) | pass | 16365 | 294 | 0 | 4.005 | 3/3 filas, suma coherente: sí |
| contexto/libro-3202 (17) | pass | 65518 | 294 | 0 | 12.834 | 3/3 filas, suma coherente: sí |

9/10 aciertos automáticos · 0 errores de infraestructura · 0 infracciones · 1 por revisar

### nemochonk-nano · d69318de DMix-Q2_K MTP off low

| Caso (semilla) | Resultado | Entrada inicial | Salida acumulada | Acciones | s | Diagnóstico |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| bug/intervalos (17) | pass | 180 | 2235 | 0 | 22.485 |  |
| bug/saldos (17) | pass | 129 | 421 | 0 | 4.45 |  |
| plan/entrega (17) | pass | 147 | 827 | 0 | 8.186 |  |
| diseño/cola (17) | pass | 269 | 1061 | 0 | 10.589 |  |
| asistencia/agenda (17) | pass | 225 | 226 | 2 | 2.48 |  |
| delegación/revisión (17) | pass | 192 | 714 | 2 | 7.511 |  |
| flujo/migración (17) | pass | 205 | 852 | 11 | 9.031 |  |
| abierta/sincronización (17) | review | 128 | 1226 | 0 | 12.057 |  |
| contexto/libro-195 (17) | wrong_answer | 2653 | 215 | 0 | 4.412 | 3/3 filas, suma coherente: no |
| contexto/libro-796 (17) | wrong_answer | 10466 | 219 | 0 | 10.626 | 3/3 filas, suma coherente: no |
| contexto/libro-3202 (17) | pass | 41744 | 267 | 0 | 36.008 | 3/3 filas, suma coherente: sí |

8/10 aciertos automáticos · 0 errores de infraestructura · 0 infracciones · 1 por revisar

- diseño/cola (17) · improved
- abierta/sincronización (17) · unscored
- contexto/libro-195 (17) · regressed
- contexto/libro-796 (17) · regressed
