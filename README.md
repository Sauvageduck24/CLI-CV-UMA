# CLI-CV-UMA

CLI de solo lectura para el [Campus Virtual de Informática de la UMA](https://informatica.cv.uma.es/). Proyecto independiente. Usa la cuenta y los permisos del estudiante.

## Instalar en Windows 11

Desde la raíz del repositorio con Python 3.11 o posterior y Microsoft Edge instalado:

```powershell
python -m pip install .\agent-harness
uma login
uma status
uma courses
```

Para desarrollo, usa `python -m pip install -e ".\agent-harness[test]"`. Si Edge no está disponible, usa `uma login --browser chrome` o instala Chromium con `python -m playwright install chromium` y ejecuta `uma login --browser chromium`.

El navegador se abre en una sesión aislada para el acceso manual a iDUMA. Windows DPAPI cifra las cookies de Moodle bajo la cuenta local. Los siguientes comandos reutilizan la sesión hasta que Moodle la invalida. `uma logout` borra la sesión local. Los datos se guardan en `%LOCALAPPDATA%\UmaMoodle`. `UMA_DATA_DIR` permite elegir otra ubicación. Mantén esa ubicación fuera de repositorios compartidos.

## Comandos

| Comando | Resultado |
| --- | --- |
| `uma discover [--course CURSO]` | Tipos de actividad y navegación visible |
| `uma sections CURSO` | Secciones, incluidas las pestañas OneTopic |
| `uma resources CURSO [--type TIPO]` | Actividades con sus identificadores Moodle |
| `uma materials CURSO` | Documentos accesibles y sus identificadores de descarga |
| `uma download CURSO DOCUMENTO -o CARPETA` | Descarga un documento por ID de material o ID de módulo cuando contiene un único documento |
| `uma sync CURSO -o CARPETA` | Descarga los documentos disponibles y revalida las versiones locales |
| `uma changes CURSO` | Detecta altas, cambios y bajas frente a su propia revisión anterior |
| `uma assignments [--course CURSO]` | Tareas y fechas visibles |
| `uma submission CURSO MÓDULO` | Estado y fechas de una entrega propia |
| `uma grades CURSO` | Informe personal de calificaciones de Moodle |
| `uma forums CURSO` | Foros y tablones de avisos |
| `uma topics CURSO FORO` | Hilos de un foro |
| `uma discussion CURSO FORO HILO` | Mensajes de un hilo |
| `uma announcements CURSO [--read]` | Avisos y, opcionalmente, sus mensajes |
| `uma calendar [--month AAAA-MM] [--course CURSO]` | Próximos eventos o mes completo |
| `uma search TEXTO [--course CURSO] [--refresh]` | Búsqueda en el índice SQLite |
| `uma repl` | Sesión interactiva |

`uma --json courses` y `uma courses --json` devuelven un resultado JSON. Los errores JSON usan `error.code` y `error.message`. El código de salida 3 indica que una operación necesita una sesión válida. `uma status` permite consultar ese estado como datos. Sin subcomando, `uma` abre el REPL en una terminal interactiva. El alias `cli-anything-uma` ofrece los mismos comandos.

`uma --dry-run sync CURSO -o CARPETA` evalúa el estado remoto sin escribir archivos ni actualizar la caché. La primera llamada a `changes` registra una referencia inicial. `sync` usa una referencia por carpeta de destino. Las bajas se informan y los archivos descargados se conservan. Una versión nueva del mismo archivo reemplaza su copia administrada al sincronizar.

`search` busca por título, nombre de archivo, sección y descripción. Tras `sync` también puede buscar texto extraíble en documentos PDF, TXT y HTML compatibles. La búsqueda trabaja con el último índice local. Usa `--refresh` para actualizar el inventario desde Moodle. Los enlaces a servicios externos se muestran como actividades. Las descargas de curso cubren los documentos que Moodle sirve desde el mismo sitio. La disponibilidad de notas, plazos y recursos depende del curso y sus permisos.

Consulta el [análisis de Moodle](UMA.md) y el [plan y resultados de pruebas](agent-harness/cli_anything/uma/tests/TEST.md). Ejecuta las pruebas desde la ra?z:

```powershell
$env:CLI_ANYTHING_FORCE_INSTALLED = "1"
python -m pytest agent-harness/cli_anything/uma/tests -v --tb=no
```

Las instrucciones para Codex y Claude Code se cargan desde la ra?z. Puedes invocar la skill con `$cli-anything-uma` en Codex o `/cli-anything-uma` en Claude Code.

Para usar el CLI como asistente de estudio y prácticas, consulta [CV-UMA-AGENT](https://github.com/Sauvageduck24/CV-UMA-AGENT).
