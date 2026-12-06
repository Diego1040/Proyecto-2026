# Plataforma Ayllu Basket

Plataforma web para el **Club Deportivo Ayllu Basket** (Arica): inscripción de jugadores, asistencia y nóminas, cuotas y pagos en línea con Webpay Plus, y gestión institucional del club.

Proyecto de Título · TIHI84 · Ingeniería en Informática · INACAP Sede Arica
Equipo: Miguel, Diego y Bryan · Docente: Rodrigo Tapia Santis

---

## Módulos

| Aplicación | Qué hace | HU |
| --- | --- | --- |
| `usuarios` | Inscripción, validación de solicitudes, activación y recuperación de cuentas con RUT, perfiles, categorías automáticas, importación desde Excel | HU-01 a HU-05, HU-19 |
| `deportivo` | Planificación de entrenamientos, asistencia, calendario, reporte de lesiones, nóminas con PDF e historial | HU-06 a HU-10, HU-20 |
| `finanzas` | Cuotas mensuales, pagos con Webpay Plus, pagos manuales, estado de cuenta y comprobantes PDF, becas, morosidad, inactividad temporal | HU-11 a HU-15 |
| `institucional` | Normativa con versiones, actas y Comité de Disciplina | HU-16 a HU-18 |

HU-23 (asistente virtual) fue excluida del alcance por indicación del docente.

## Tecnologías

- Python 3.12 o superior
- Django 6.1.1
- SQLite3
- transbank-sdk 6.1.0 (Webpay Plus, ambiente de integración)
- reportlab y pypdf (PDF), openpyxl (Excel)

## Instalación

```bash
git clone https://github.com/Diego1040/Proyecto-2026.git
cd Proyecto-2026

# Entorno virtual
python -m venv venv
# Windows
venv\Scripts\activate
# Linux / macOS
source venv/bin/activate

pip install -r requirements.txt
```

## Preparar la base de datos

```bash
python manage.py migrate
python manage.py cargar_categorias          # 11 categorías de la temporada
python manage.py configurar_tesoreria       # grupo y permisos de Tesorería
python manage.py configurar_institucional   # grupos Secretaría y Comité de Disciplina
python manage.py configurar_inactividad     # permisos de Gestión de inactividad para Administración
python manage.py createsuperuser            # se inicia sesión con RUT (ej. 11111111-1)
```

Los roles (Administración, Tesorería, Entrenador, Secretaría, Comité de Disciplina) se asignan como grupos desde `/admin/`.

En una instalación existente, ejecuta `python manage.py configurar_inactividad` después de migrar y de tener creado el grupo Administración. El comando se puede repetir y concede consulta, alta y reincorporación en **Mi panel → Gestión de inactividad**.

## Uso

```bash
python manage.py runserver
```

Abrir http://127.0.0.1:8000/ e iniciar sesión con RUT y contraseña.

Tareas de administración:

```bash
# Generar las cuotas de un mes (con --simular solo calcula, no guarda)
python manage.py generar_cuotas_mensuales --periodo 2026-11 --simular
python manage.py generar_cuotas_mensuales --periodo 2026-11

# Importar jugadores desde la planilla del club (también existe la pantalla /administracion/importar-jugadores/)
python manage.py importar_jugadores planilla.xlsx --validar --temporada 2026
python manage.py importar_jugadores planilla.xlsx --importar --temporada 2026
```

### Pagos con Webpay Plus

La integración usa el **ambiente de integración de Transbank** con sus credenciales públicas de prueba, por lo que no se realizan cobros reales. Las tarjetas de prueba están en la [documentación de Transbank](https://www.transbankdevelopers.cl/documentacion/como_empezar#ambientes). Se necesita conexión a internet.

### Correos

El sistema envía correos al recibir una solicitud de inscripción, al aprobarla (con el enlace de activación de cuenta), al rechazarla (con el motivo) y para recuperar la contraseña.

Sin configuración, los correos se muestran en la consola donde corre `runserver`. Para que lleguen de verdad a la casilla del destinatario, definir en la misma terminal, antes de `runserver`, una cuenta de Gmail con verificación en dos pasos y una contraseña de aplicación:

```powershell
# Windows (PowerShell)
$env:AYLLU_EMAIL_USUARIO = "cuenta@gmail.com"
$env:AYLLU_EMAIL_CLAVE = "contraseña de aplicación de 16 letras"
python manage.py runserver
```

La contraseña nunca se escribe en el código ni se sube al repositorio. Para otro proveedor se pueden definir también `AYLLU_EMAIL_HOST` y `AYLLU_EMAIL_PUERTO`.

## Pruebas

```bash
python manage.py test
```

Resultado esperado: **426 pruebas, OK**. Para probar una aplicación:

```bash
python manage.py test deportivo
```

## Ramas

| Rama | Uso |
| --- | --- |
| `main` | Versión estable y entregable |
| `testing` | Integración de las ramas individuales para ejecutar el plan de pruebas |
| `feature/miguel`, `feature/diego`, `feature/bryan` | Trabajo de cada integrante |

## Datos personales

El sistema maneja datos de menores de edad (Ley 19.628 y Ley 21.719). **No se suben al repositorio** bases de datos (`*.sqlite3`) ni planillas del club (`*.xlsx`); ambas están en `.gitignore`. Para demostraciones se usan datos ficticios.
El despliegue propuesto es un VPS en AWS Lightsail (Ubuntu 24.04, Nginx, Gunicorn y HTTPS). Antes de publicar se debe mover `SECRET_KEY` a una variable de entorno, desactivar `DEBUG`, definir `ALLOWED_HOSTS`, configurar el correo de envío (variables `AYLLU_EMAIL_*`) y usar las credenciales comerciales de Transbank.

## RF-017 en la demo de Windows (puerto 8003)

Después de actualizar el código, usa las rutas locales del repositorio y del administrador de demos. La migración `usuarios.0023` conserva los períodos anteriores. En PowerShell, desde el repositorio, adapta las dos rutas a tu equipo:

```powershell
$rf017 = @{
    Python = 'C:\ProyectosDjango\2\Proyecto-2026\venv\Scripts\python.exe'
    DemoRaiz = 'C:\ProyectosDjango\2\Demo-bryan-evaluacion-02'
}
& (Join-Path $rf017.DemoRaiz 'detener.ps1') 8003
& (Join-Path $rf017.DemoRaiz 'respaldar.ps1') 8003
# Continúa después de comprobar que el respaldo terminó correctamente.
$base = Join-Path $rf017.DemoRaiz 'estados/8003'
$activo = (Get-Content (Join-Path $base 'estado.json') -Raw | ConvertFrom-Json).activo
$env:DJANGO_SETTINGS_MODULE = 'settings_demo'
$env:AYLLU_DEMO_PUERTO = '8003'
$env:AYLLU_DEMO_ESTADO = Join-Path $base $activo
$env:PYTHONPATH = (Join-Path $rf017.DemoRaiz 'config') + ';' + $PWD.Path
& $rf017.Python manage.py migrate --noinput
if ($LASTEXITCODE -ne 0) { throw 'Revisa la migración antes de instalar la tarea.' }
.\programar_inactividad.ps1 @rf017 -Instalar
.\programar_inactividad.ps1 @rf017 -Simular
```

Para iniciar el servidor ejecuta `iniciar.ps1 8003` desde la carpeta de demos.

La tarea **Ayllu Basket - Inactividad 8003** se ejecuta cada cinco minutos con la cuenta que la instala. Requiere una sesión de Windows iniciada, que puede estar bloqueada. Se recuperan ejecuciones perdidas al volver a estar disponible el equipo y cada pasada procesa todas las fechas vencidas. El Programador omite instancias simultáneas. El comando también bloquea ejecuciones paralelas sobre la misma base. El servidor web puede estar cerrado. Para consultar el resultado:

```powershell
Get-ScheduledTaskInfo -TaskName 'Ayllu Basket - Inactividad 8003'
Get-Content (Join-Path $rf017.DemoRaiz ('estados/8003/inactividad-' + (Get-Date -Format yyyy-MM) + '.log')) -Tail 10
```

**Demostrar las dos transiciones en minutos.** Ejecuta `.\programar_inactividad.ps1 @rf017 -PrepararDemo` una vez. Crea un jugador ficticio y reproduce una programación atrasada con inicio ayer y regreso hoy. Anota el identificador. En la siguiente pasada, Windows registra el inicio y el regreso en orden. Busca «Receso Automático» en Gestión de inactividad y consulta las operaciones del jugador indicado. El historial distingue las fechas efectivas de la hora en que la tarea se ejecutó. Este ejemplo conserva el jugador para revisión y cada repetición crea otro jugador ficticio.

**Operación normal.** El servicio se invoca con `python manage.py procesar_periodos_inactividad` en el entorno Django correspondiente. `--simular` muestra los inicios, cierres y omisiones sin escrituras ni correos. Las notificaciones de la demo quedan en archivos. En el historial de cada evento se guarda el resultado del correo. Para suspender la tarea local usa `Disable-ScheduledTask -TaskName 'Ayllu Basket - Inactividad 8003'`. La instalación de Windows y la configuración local de la demo se realizan en cada equipo.

**Fechas y cobranza.** La fecha prevista es el primer día activo para Deportivo. Para las mensualidades se conserva el mes completo de reincorporación cubierto por el receso, incluso al generar por adelantado. La programación de Finanzas distribuida en `programar_finanzas_ayllu.ps1` prepara el mes siguiente el día 23 a las 08:00. Pasar al día 1 requiere coordinar el disparador mensual y quitar `--proximo-mes` para cobrar el mes en curso.
