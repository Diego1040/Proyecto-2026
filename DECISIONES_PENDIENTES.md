# Decisiones pendientes con el equipo y el club

## Vinculaciones y administración

| Tema | Situación actual y decisión por validar |
| --- | --- |
| Cantidad de vínculos | No hay límite por jugador ni por apoderado. Definir límites y cómo tratar las relaciones existentes si se introduce uno. |
| Apoderado principal | Puede faltar. Si existe, solo puede haber uno activo por jugador. Evaluar si debe ser obligatorio y qué debe ocurrir al desvincularlo, incluida la selección de un reemplazo. |
| Solo consulta | Puede existir un vínculo activo sin autorización de gestión. Confirmar si el club necesita esa modalidad y qué casos la justifican. |
| Corrección administrativa de nombres | Las fichas con cuenta asociada restringen la edición de nombres. Definir evidencia, responsable, sincronización de identidad y auditoría. |
| Mayoría de edad | Las vinculaciones manuales nuevas usan la edad cronológica. Cumplir 18 años no desactiva vínculos históricos ni crea una cuenta personal. Definir transición, plazos y accesos que deben revocarse. |
| Gestión de cuentas desde fichas | Acordar qué operaciones de cuenta, si alguna, corresponden a cada ficha y cuáles requieren permisos separados. |
| Gestión de usuarios para personal | F.1 se limita a Administración, Tesorería, Secretaría y Comité de Disciplina. Queda pendiente definir dónde administrar el acceso y editar las fichas de jugadores, apoderados y entrenadores. |
| Cuentas con varios roles | Determinar cómo se aplican las acciones a una cuenta que también tiene otro perfil o un rol del club. Una operación de ficha no debería revocar funciones ajenas implícitamente. |
| Historial de auditoría | Evaluar mostrar un historial de operaciones administrativas en las fichas de jugadores y apoderados, reutilizando Auditoría cuando sea suficiente. Definir permisos, datos visibles y navegación. |
| Correo vigente | Validar una fuente canónica para cuentas vinculadas, el tratamiento de perfiles sin cuenta y el procedimiento de cambio descrito abajo. |
| Portal Mis jugadores | Evaluar una presentación compacta y desplegable de las fichas vinculadas. |
| Accesos directos del portal | Evaluar accesos a cuotas y salud desde cada jugador, respetando los permisos y estados vigentes. |
| Rediseño visual | Mejorar durante OpenDesign la presentación de Gestión deportiva, la distribución de las tablas y la jerarquía visual de las acciones, selección y confirmaciones de vinculación. Mantener las reglas vigentes. |

## Posibles ampliaciones posteriores

Los bloques G y E y las ampliaciones F.2 y F.3 quedan pendientes. F.2 contempla el alta y la activación de cuentas institucionales nuevas con un único rol autorizado. Las cuentas existentes conservan sus roles. F.3 contempla editar nombres, apellidos y teléfono de cuentas exclusivamente institucionales.

**F.1 y gestión de estado de cuentas.** El listado, el detalle y el cambio de estado requieren que la cuenta consultada tenga uno de los cuatro roles institucionales. Se conservan los roles y perfiles asociados. Las cuentas privilegiadas y las que combinan una ficha de jugador con un rol institucional se derivan a revisión. Los cambios efectivos de acceso se auditan.

**Límite de interfaz para RF-017 y otras cuentas.** Las cuentas de jugador, apoderado o entrenador sin un rol institucional quedan fuera de las rutas de consulta y cambio de estado de Gestión de usuarios. Se conserva la lógica de RF-017 que vinculaba la deshabilitación o reactivación de la cuenta de un jugador con su período de inactividad. Se podrá reutilizar si se aprueba administrarla desde otro módulo. El registro y cierre de períodos deportivos continúa disponible en Gestión de inactividad.

La pestaña «Solicitudes de acceso» permanece oculta en la navegación compartida de Gestión de jugadores y apoderados hasta que se implemente el bloque G.

**H reducido y acceso de adultos sin cuenta.** Administración puede habilitar el acceso de adultos activos sin cuenta ni solicitudes en trámite, incluidos los importados. Se vincula una cuenta pendiente a la ficha original y el jugador fija su contraseña por correo. Una ficha sin activar sigue sin permitir el ingreso. La versión deja fuera a los jugadores inactivos porque la política actual distingue estado deportivo y acceso de cuenta. Queda pendiente acordar cuándo se les debe dar un alta nueva y cómo tratar identidades con cuentas preexistentes o perfiles múltiples.

## Diagnóstico de correo y teléfono

| Campo o recorrido | Comportamiento actual |
| --- | --- |
| `Usuario.email` | Campo de correo heredado de Django. Lo consumen recuperación, activación de cuentas y notificaciones que eligen el correo de la cuenta. El identificador de inicio de sesión es `Usuario.rut`. |
| `Apoderado.email` | Correo de contacto de la ficha, que puede existir antes de la cuenta. Se usa en inscripción de menores y como respaldo en notificaciones financieras. |
| `Jugador.email` en adultos | Correo de la ficha con el que se solicita acceso, se prepara la cuenta al aprobar la inscripción y se envían comunicaciones de esa solicitud. También puede actuar como respaldo en finanzas. |
| Datos personales de la cuenta | `MiCuentaForm` valida formato y verifica que no exista otra cuenta con el mismo correo sin distinguir mayúsculas. `actualizar_datos_cuenta` guarda solo `Usuario.email` y `Usuario.telefono` junto a los demás campos generales, con auditoría de campos. El cambio de correo es inmediato y puede dejar las fichas desincronizadas. |
| Mis jugadores | En `perfil_apoderado` se actualizan `Apoderado.telefono` y `Apoderado.email`. Si cambió el correo de la ficha, también se escribe en `Usuario.email` y en la ficha de jugador de la misma cuenta solo si esta todavía coincidía con el correo anterior no vacío. No se actualizan los teléfonos de Usuario ni del jugador. El correo nuevo no se verifica. Si el correo de la ficha no cambia, guardar el teléfono no corrige divergencias previas. |
| Perfil del jugador | Actualiza `Jugador.telefono`. El correo de jugador no se edita desde ese perfil y el cambio de teléfono no modifica `Usuario.telefono`. |
| Activación y recuperación | La activación pública verifica RUT y `Usuario.email`, y envía el enlace a ese correo si la cuenta es elegible. La invitación al personal técnico también usa `Usuario.email`. La recuperación usa la vista de Django y el correo de la cuenta activa con contraseña utilizable. |
| Notificaciones | Las de inscripción usan el correo de la ficha del adulto o del apoderado designado para el menor, según el evento. Al aprobar, se usa el correo de la cuenta si se envía un enlace de activación, o el del titular si se envía el aviso de aprobación. Finanzas prioriza el correo de la cuenta destinataria, con respaldo en el del apoderado y, para adultos, en el de la ficha del jugador. |
| Administración | Las fichas administrativas y Gestión de usuarios no ofrecen un cambio de correo en estos bloques. Django Admin sí expone los campos a usuarios con acceso de staff y permisos de cambio sobre los respectivos modelos. Esas ediciones pueden generar divergencias o desviar avisos y enlaces de recuperación. Un rol Administración por sí solo no concede acceso al Django Admin. |

Fuentes de código: [modelos](usuarios/models.py), [perfiles](usuarios/views.py), [formulario de datos personales](usuarios/forms_mi_cuenta.py), [servicio de cuenta](usuarios/services_mi_cuenta.py), [inscripción y activación](usuarios/services.py), [rutas de recuperación](ayllubasket/urls.py), [invitaciones técnicas](deportivo/views_cuerpo_tecnico.py), [notificaciones financieras](finanzas/services.py) y [Django Admin](usuarios/admin.py).

Para futuras decisiones, considerar `Usuario.email` como correo canónico de cuentas vinculadas y conservar un contacto de ficha cuando aún no exista cuenta. Inventariar divergencias y resolverlas con la persona antes de sincronizar. Mantener el correo anterior vigente hasta verificar el nuevo mediante un enlace temporal de un solo uso y reautenticar al solicitante. Validar la unicidad también al confirmar, actualizar los campos que representen la misma identidad de forma transaccional, invalidar enlaces previos y avisar al correo anterior. Definir aparte las correcciones asistidas por Administración cuando ya no se tiene acceso al correo anterior.

## Diagnóstico de autorización de gestión

`ApoderadoJugador.puede_gestionar` se introdujo en el commit `d827070` del 19 de septiembre de 2026, «Agregar modelo ApoderadoJugador y reglas de vinculo».

- **Solo consulta.** Un apoderado con cuenta habilitada y vínculo activo puede ver al jugador en su portal, su ficha, estado de solicitud y resumen de asistencia. La visibilidad de categorías en calendario consulta vínculos activos.
- **Con autorización de gestión.** Un vínculo activo habilita, adicionalmente, la consulta de cuotas, saldos, historial y comprobantes y el pago de cuotas de ese jugador, el acceso a resúmenes de morosidad y el reporte de alertas de salud para jugadores aprobados según su estado deportivo. También influye en la selección del destinatario de cobranza y en la selección del principal para notificaciones de inscripción. La autorización no concede permisos de entrenador ni facultad de validar reportes. Los avisos de cobranza ya dirigidos a la cuenta pueden conservarse después de retirar el acceso al saldo actual.
- **Simplificar la opción.** Tratar todo vínculo activo como gestión ampliaría acceso a información financiera, pagos y reportes de salud de los vínculos de solo consulta. Mantener todos en solo consulta retiraría esas operaciones a familias autorizadas. Cualquier cambio requiere acordar la política, revisar datos y notificaciones y probar ambas rutas junto con casos de cuenta desactivada, vínculos históricos y múltiples roles.

Fuentes de código: [portal y panel](usuarios/views.py), [acceso financiero](finanzas/views.py), [destinatarios](finanzas/services.py), [reporte de salud y calendario](deportivo/services.py) y [aprobación de inscripción](usuarios/services.py).
