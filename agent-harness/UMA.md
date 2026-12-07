# Arquitectura de CV UMA Informática

La UMA opera una instalación de Moodle con el tema `uma`. El acceso público de `informatica.cv.uma.es` conduce al inicio SAML de iDUMA en `idp.uma.es`. El HTML autenticado expone la identidad de sesión y la clave AJAX en `M.cfg`. El usuario completa el formulario y el segundo factor, cuando corresponda, en Edge o Chromium. El CLI guarda las cookies del origen Moodle cifradas para el usuario local con DPAPI.

## Mapa de operaciones

| Función | Fuente |
| --- | --- |
| Matrículas | `core_course_get_enrolled_courses_by_timeline_classification` con las categorías `all` y `hidden` |
| Calendario | `core_calendar_get_calendar_monthly_view` y `core_calendar_get_calendar_upcoming_view` |
| Secciones y actividades | `/course/view.php`, pestañas OneTopic y enlaces visibles a `/course/section.php` |
| Archivos | Actividades Resource, archivos Moodle `pluginfile.php` y adjuntos enlazados en páginas compatibles |
| Tareas y estado | Páginas de `mod_assign` enlazadas desde el curso |
| Calificaciones | `/grade/report/user/index.php` del estudiante activo |
| Foros | Páginas visibles de `mod_forum`, listados de discusiones y mensajes |
| Búsqueda y cambios | SQLite, validadores HTTP por URL final y huella SHA-256 |

El servidor ofreció el AJAX de cursos y calendario a la cuenta comprobada. En esa sesión, `core_course_get_contents`, `mod_assign_get_assignments`, `gradereport_user_get_grade_items` y `mod_forum_get_forums_by_courses` devolvieron `servicenotavailable` por la interfaz AJAX. Moodle también documenta un servicio REST con token emitido por la instancia. La documentación pública de la UMA consultada describe iDUMA como mecanismo de acceso para estudiantes y no documenta un token de autoservicio para esta instancia. Las preferencias de la cuenta comprobada mostraron la sección RSS en Claves de seguridad, sin una sección de tokens para servicios web.

Los únicos POST del CLI ejecutan las tres consultas AJAX enumeradas arriba. La navegación autenticada por HTTP permanece en el origen de Informática. La descarga solo acepta IDs obtenidos de los materiales de un curso matriculado. Moodle aplica sus permisos y puede registrar las vistas de recursos de la misma forma que al abrirlos en el navegador. El alcance es el centro de Informática en este servidor.

Las descargas se publican en disco de forma atómica tras verificar tamaño y calcular SHA-256. El índice y las referencias de sincronización pertenecen al usuario Moodle. La sincronización vuelve a consultar el inventario y usa ETag y Last-Modified donde Moodle los proporciona. Las respuestas sin validadores se cotejan por hash. Los intervalos entre peticiones se aplican por proceso. SQLite y el bloqueo por curso y destino protegen las referencias concurrentes.

## Fuentes

- [Presentación oficial del Campus Virtual UMA](https://www.uma.es/servicio-central-de-informatica/info/164243/campus-virtual-presentacion/)
- [Moodle External Services](https://moodledev.io/docs/6.0/apis/subsystems/external)
- [Moodle AJAX](https://moodledev.io/docs/6.0/guides/javascript/ajax)
- [Código fuente de Moodle](https://github.com/moodle/moodle)
- [Claves de seguridad de Moodle](https://docs.moodle.org/503/en/How_to_get_a_security_key)
