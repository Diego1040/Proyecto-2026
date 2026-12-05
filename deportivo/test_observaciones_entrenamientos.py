"""
Observaciones del profe (1 de diciembre) sobre entrenamientos y asistencia:
- Los entrenamientos que ya terminaron (fecha, hora y duración) no aparecen en "Próximos".
- Tipos de entrenamiento estandarizados, con "Otro".
- No se puede pasar lista si la categoría no tiene jugadores.
- "Justificado" exige escribir la justificación.
- La lista ya pasada se puede ver y editar.
"""
from datetime import date, datetime, time, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Categoria, Jugador

from .models import Asistencia, Entrenamiento, PerfilEntrenador
from .services import (
    TIPO_ENTRENAMIENTO_OTRO,
    TIPOS_ENTRENAMIENTO,
    entrenamiento_terminado,
    registrar_asistencia,
)


class EntrenamientosObservacionesTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.u13 = Categoria.objects.get(nombre="U13 Damas")

        cls.entrenador = Usuario.objects.create_user(rut="33333333-3", password="clave-segura-123")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        perfil = PerfilEntrenador.objects.create(usuario=cls.entrenador)
        perfil.categorias.add(cls.u15, cls.u13)

        cls.tomas = Jugador.objects.create(
            rut="22333444-K", nombres="Tomas", apellidos="Vergara",
            fecha_nacimiento=date(2012, 2, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
        )

    def crear(self, *, fecha=None, hora="10:00", duracion=90, categoria=None, nombre="Técnico"):
        return Entrenamiento.objects.create(
            categoria=categoria or self.u15, nombre=nombre, duracion=duracion,
            fecha=fecha or timezone.localdate(), hora_inicio=hora, objetivo="Pases",
            responsable=self.entrenador, creado_por=self.entrenador,
        )

    # ---------- Próximos: fecha + hora + duración ----------
    def test_terminado_considera_hora_y_duracion(self):
        hoy = timezone.localdate()
        e = self.crear(fecha=hoy, hora=time(10, 0), duracion=90)
        a_las = lambda h, m: timezone.make_aware(datetime.combine(hoy, time(h, m)))
        self.assertFalse(entrenamiento_terminado(e, a_las(9, 0)))    # todavía no empieza
        self.assertFalse(entrenamiento_terminado(e, a_las(11, 0)))   # en curso
        self.assertTrue(entrenamiento_terminado(e, a_las(11, 30)))   # terminó 11:30
        self.assertTrue(entrenamiento_terminado(e, a_las(20, 0)))    # el ejemplo del profe
        ayer = self.crear(fecha=hoy - timedelta(days=1), hora=time(22, 0))
        manana = self.crear(fecha=hoy + timedelta(days=1), hora=time(8, 0))
        self.assertTrue(entrenamiento_terminado(ayer))
        self.assertFalse(entrenamiento_terminado(manana))

    def test_entrenamiento_de_hoy_ya_terminado_pasa_a_anteriores(self):
        hoy = timezone.localdate()
        self.crear(fecha=hoy, hora=time(10, 0), duracion=90, nombre="Mañana ya jugado")
        self.crear(fecha=hoy + timedelta(days=1), hora=time(19, 0), nombre="Partido de práctica")
        ahora = timezone.make_aware(datetime.combine(hoy, time(20, 0)))
        self.client.force_login(self.entrenador)
        with mock.patch("deportivo.views.timezone.localtime", return_value=ahora):
            respuesta = self.client.get(reverse("deportivo:entrenamientos"))
        html = respuesta.content.decode()
        proximos, anteriores = html.split("Entrenamientos anteriores", 1)
        self.assertIn("Partido de práctica", proximos)
        self.assertNotIn("Mañana ya jugado", proximos)
        self.assertIn("Mañana ya jugado", anteriores)

    # ---------- Tipos estandarizados ----------
    def datos(self, **cambios):
        base = {
            "categoria_id": self.u15.pk, "tipo": "Táctico",
            "fecha": (timezone.localdate() + timedelta(days=2)).isoformat(),
            "hora_inicio": "18:30", "duracion": 90, "objetivo": "Defensa en zona",
        }
        base.update(cambios)
        return base

    def test_formulario_muestra_tipos_estandarizados(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:entrenamientos"))
        for tipo in TIPOS_ENTRENAMIENTO:
            self.assertContains(respuesta, f'<option value="{tipo}"')
        self.assertContains(respuesta, f'value="{TIPO_ENTRENAMIENTO_OTRO}"')

    def test_tipo_de_la_lista_queda_como_nombre(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), self.datos(tipo="Físico", nombre="ignorado"))
        self.assertTrue(Entrenamiento.objects.filter(nombre="Físico").exists())
        self.assertFalse(Entrenamiento.objects.filter(nombre="ignorado").exists())

    def test_otro_exige_escribir_el_tipo(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), self.datos(tipo=TIPO_ENTRENAMIENTO_OTRO, nombre=""))
        self.assertFalse(Entrenamiento.objects.exists())
        self.client.post(reverse("deportivo:entrenamientos"), self.datos(tipo=TIPO_ENTRENAMIENTO_OTRO, nombre="Tiro al aro"))
        self.assertTrue(Entrenamiento.objects.filter(nombre="Tiro al aro").exists())

    def test_tipo_inventado_se_rechaza(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), self.datos(tipo="Karate"))
        self.assertFalse(Entrenamiento.objects.exists())

    def test_editar_preselecciona_el_tipo(self):
        e = self.crear(fecha=timezone.localdate() + timedelta(days=2), nombre="Táctico")
        otro = self.crear(fecha=timezone.localdate() + timedelta(days=3), nombre="Tiro al aro")
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:editar_planificacion", args=[e.pk]))
        self.assertContains(respuesta, '<option value="Táctico" selected>')
        respuesta = self.client.get(reverse("deportivo:editar_planificacion", args=[otro.pk]))
        self.assertContains(respuesta, f'<option value="{TIPO_ENTRENAMIENTO_OTRO}" selected>')
        self.assertContains(respuesta, 'value="Tiro al aro"')

    # ---------- Sin jugadores no se pasa lista ----------
    def test_categoria_sin_jugadores_no_permite_pasar_lista(self):
        hoy = timezone.localdate()
        vacia = self.crear(fecha=hoy, hora=time(23, 0), categoria=self.u13, nombre="Sin nadie")
        self.client.force_login(self.entrenador)
        listado = self.client.get(reverse("deportivo:entrenamientos"))
        self.assertNotContains(listado, reverse("deportivo:tomar_asistencia", args=[vacia.pk]))
        self.assertContains(listado, "Sin jugadores")
        with self.assertRaises(ValidationError):
            registrar_asistencia(entrenamiento=vacia, usuario=self.entrenador, estados={})
        respuesta = self.client.get(reverse("deportivo:tomar_asistencia", args=[vacia.pk]))
        self.assertContains(respuesta, "no tiene jugadores activos")
        self.assertNotContains(respuesta, "Guardar asistencia")

    # ---------- Justificación ----------
    def test_justificado_exige_justificacion(self):
        e = self.crear()
        with self.assertRaises(ValidationError):
            registrar_asistencia(entrenamiento=e, usuario=self.entrenador,
                                 estados={self.tomas.pk: "JUSTIFICADO"}, justificaciones={self.tomas.pk: "   "})
        self.assertFalse(Asistencia.objects.exists())
        with self.assertRaises(ValidationError):
            registrar_asistencia(entrenamiento=e, usuario=self.entrenador,
                                 estados={self.tomas.pk: "JUSTIFICADO"}, justificaciones={self.tomas.pk: "x" * 201})
        registrar_asistencia(entrenamiento=e, usuario=self.entrenador,
                             estados={self.tomas.pk: "JUSTIFICADO"}, justificaciones={self.tomas.pk: "Certificado médico"})
        self.assertEqual(Asistencia.objects.get().justificacion, "Certificado médico")

    def test_justificacion_se_borra_si_cambia_a_presente(self):
        e = self.crear()
        registrar_asistencia(entrenamiento=e, usuario=self.entrenador,
                             estados={self.tomas.pk: "JUSTIFICADO"}, justificaciones={self.tomas.pk: "Viaje"})
        registrar_asistencia(entrenamiento=e, usuario=self.entrenador,
                             estados={self.tomas.pk: "PRESENTE"}, justificaciones={self.tomas.pk: "Viaje"})
        self.assertEqual(Asistencia.objects.get().justificacion, "")

    def test_vista_guarda_justificacion_y_muestra_editar_lista(self):
        e = self.crear()
        self.client.force_login(self.entrenador)
        url = reverse("deportivo:tomar_asistencia", args=[e.pk])
        sin = self.client.post(url, {f"estado_{self.tomas.pk}": "JUSTIFICADO"}, follow=True)
        self.assertContains(sin, "Indica la justificación de Tomas Vergara")
        self.client.post(url, {f"estado_{self.tomas.pk}": "JUSTIFICADO", f"justificacion_{self.tomas.pk}": "Enfermo"})
        self.assertEqual(Asistencia.objects.get().justificacion, "Enfermo")
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "Editar lista")
        self.assertContains(respuesta, 'value="Enfermo"')
        self.assertContains(respuesta, "Marcar todos presentes")


class PlanificarHoraPasadaTest(TestCase):
    """Un entrenamiento de hoy con una hora que ya pasó no se puede planificar."""
    setUpTestData = classmethod(EntrenamientosObservacionesTest.setUpTestData.__func__)
    datos = EntrenamientosObservacionesTest.datos

    def test_no_planifica_hoy_con_hora_pasada(self):
        hoy = timezone.localdate()
        a_las_11_40 = timezone.make_aware(datetime.combine(hoy, time(11, 40)))
        self.client.force_login(self.entrenador)
        with mock.patch("deportivo.services.timezone.localtime", return_value=a_las_11_40), \
             mock.patch("deportivo.services.timezone.localdate", return_value=hoy):
            respuesta = self.client.post(reverse("deportivo:entrenamientos"),
                                         self.datos(fecha=hoy.isoformat(), hora_inicio="10:00"), follow=True)
            self.assertFalse(Entrenamiento.objects.exists())
            self.assertContains(respuesta, "Esa hora de hoy ya pasó")
            self.client.post(reverse("deportivo:entrenamientos"), self.datos(fecha=hoy.isoformat(), hora_inicio="18:00"))
        self.assertTrue(Entrenamiento.objects.exists())


class PlanificarConservaDatosTest(TestCase):
    """Si la planificación tiene un error, no se pierde lo que se escribió."""
    setUpTestData = classmethod(EntrenamientosObservacionesTest.setUpTestData.__func__)
    datos = EntrenamientosObservacionesTest.datos

    def test_error_conserva_lo_escrito(self):
        self.client.force_login(self.entrenador)
        url = reverse("deportivo:entrenamientos")
        lejana = (timezone.localdate() + timedelta(days=400)).isoformat()
        respuesta = self.client.post(url, self.datos(categoria_id=self.u15.pk, tipo="Físico", fecha=lejana,
                                                     hora_inicio="19:15", duracion=75, objetivo="Resistencia aeróbica"), follow=True)
        self.assertFalse(Entrenamiento.objects.exists())
        self.assertContains(respuesta, f'<option value="{self.u15.pk}" selected>')
        self.assertContains(respuesta, '<option value="Físico" selected>')
        self.assertContains(respuesta, 'value="19:15"')
        self.assertContains(respuesta, 'value="75"')
        self.assertContains(respuesta, "Resistencia aeróbica</textarea>")
        # Al recargar, el formulario vuelve a quedar limpio
        self.assertNotContains(self.client.get(url), "Resistencia aeróbica</textarea>")


class JustificacionPorLicenciaTest(TestCase):
    """
    Conexión entre roles: el apoderado reporta una licencia, el entrenador la valida
    y al pasar lista el jugador aparece "Justificado" con el motivo ya escrito.
    """
    setUpTestData = classmethod(EntrenamientosObservacionesTest.setUpTestData.__func__)
    crear = EntrenamientosObservacionesTest.crear

    def licencia(self, estado, inicio, fin):
        from .models import ReporteLesion
        return ReporteLesion.objects.create(
            jugador=self.tomas, tipo=ReporteLesion.Tipo.LICENCIA, descripcion="Esguince de tobillo",
            fecha_inicio=inicio, fecha_fin=fin, estado=estado, reportado_por=self.entrenador,
        )

    def test_licencia_validada_sugiere_justificado(self):
        from .models import ReporteLesion
        hoy = timezone.localdate()
        e = self.crear(fecha=hoy, hora=time(23, 0))
        self.licencia(ReporteLesion.Estado.VALIDADO, hoy - timedelta(days=1), hoy + timedelta(days=6))
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:tomar_asistencia", args=[e.pk]))
        self.assertContains(respuesta, "Restricción validada vigente para esta fecha")
        self.assertContains(respuesta, f'value="Licencia médica: Esguince de tobillo (hasta {(hoy + timedelta(days=6)):%d/%m})"')
        self.assertContains(respuesta, 'value="JUSTIFICADO" checked disabled')
        self.assertContains(respuesta, f'name="estado_{self.tomas.pk}" value="JUSTIFICADO"')
        self.assertNotContains(respuesta, f'name="estado_{self.tomas.pk}" value="PRESENTE"')

    def test_licencia_pendiente_o_vencida_no_sugiere(self):
        from .models import ReporteLesion
        hoy = timezone.localdate()
        e = self.crear(fecha=hoy, hora=time(23, 0))
        self.licencia(ReporteLesion.Estado.PENDIENTE, hoy, hoy + timedelta(days=3))
        self.licencia(ReporteLesion.Estado.VALIDADO, hoy - timedelta(days=10), hoy - timedelta(days=1))
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:tomar_asistencia", args=[e.pk]))
        self.assertNotContains(respuesta, "Justificado por licencia validada")

    def test_no_reemplaza_lo_ya_registrado(self):
        from .models import ReporteLesion
        hoy = timezone.localdate()
        e = self.crear(fecha=hoy, hora=time(23, 0))
        registrar_asistencia(entrenamiento=e, usuario=self.entrenador, estados={self.tomas.pk: "PRESENTE"})
        self.licencia(ReporteLesion.Estado.VALIDADO, hoy, hoy + timedelta(days=3))
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:tomar_asistencia", args=[e.pk]))
        self.assertNotContains(respuesta, "Justificado por licencia validada")
        self.assertContains(respuesta, "Registro histórico conservado")
        self.assertContains(respuesta, 'value="PRESENTE" checked disabled')
        self.assertContains(respuesta, f'name="estado_{self.tomas.pk}" value="PRESENTE"')


    def test_post_manipulado_no_permite_presente_con_restriccion_validada(self):
        from .models import Asistencia, ReporteLesion

        hoy = timezone.localdate()
        entrenamiento = self.crear(fecha=hoy, hora=time(23, 0))
        self.licencia(ReporteLesion.Estado.VALIDADO, hoy - timedelta(days=1), hoy + timedelta(days=3))
        self.client.force_login(self.entrenador)

        respuesta = self.client.post(
            reverse("deportivo:tomar_asistencia", args=[entrenamiento.pk]),
            {f"estado_{self.tomas.pk}": "PRESENTE"},
        )

        self.assertEqual(respuesta.status_code, 302)
        asistencia = Asistencia.objects.get(entrenamiento=entrenamiento, jugador=self.tomas)
        self.assertEqual(asistencia.estado, Asistencia.Estado.JUSTIFICADO)
        self.assertIn("Licencia médica", asistencia.justificacion)

    def test_registro_previo_a_validacion_se_conserva_al_guardar_lista(self):
        from .models import Asistencia, ReporteLesion

        hoy = timezone.localdate()
        entrenamiento = self.crear(fecha=hoy, hora=time(23, 0))
        registrar_asistencia(
            entrenamiento=entrenamiento,
            usuario=self.entrenador,
            estados={self.tomas.pk: Asistencia.Estado.PRESENTE},
        )
        asistencia = Asistencia.objects.get(entrenamiento=entrenamiento, jugador=self.tomas)
        modificado_original = asistencia.modificado_en

        # La licencia se valida después de que la asistencia ya estaba guardada.
        self.licencia(ReporteLesion.Estado.VALIDADO, hoy, hoy + timedelta(days=3))
        registrar_asistencia(
            entrenamiento=entrenamiento,
            usuario=self.entrenador,
            estados={self.tomas.pk: Asistencia.Estado.AUSENTE},
        )

        asistencia.refresh_from_db()
        self.assertEqual(asistencia.estado, Asistencia.Estado.PRESENTE)
        self.assertEqual(asistencia.modificado_en, modificado_original)

        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:tomar_asistencia", args=[entrenamiento.pk]))
        self.assertContains(respuesta, "Registro histórico conservado")
        self.assertContains(respuesta, f'name="estado_{self.tomas.pk}" value="PRESENTE"')

    def test_restriccion_validada_fija_justificado_y_no_muestra_presente(self):
        from .models import ReporteLesion

        hoy = timezone.localdate()
        entrenamiento = self.crear(fecha=hoy, hora=time(23, 0))
        self.licencia(ReporteLesion.Estado.VALIDADO, hoy, hoy + timedelta(days=3))
        self.client.force_login(self.entrenador)

        respuesta = self.client.get(reverse("deportivo:tomar_asistencia", args=[entrenamiento.pk]))

        self.assertContains(respuesta, 'data-restringido="true"')
        self.assertContains(respuesta, 'value="JUSTIFICADO" checked disabled')
        self.assertNotContains(respuesta, f'name="estado_{self.tomas.pk}" value="PRESENTE"')


class JustificacionVariasRestriccionesTest(TestCase):
    setUpTestData = classmethod(EntrenamientosObservacionesTest.setUpTestData.__func__)

    def test_usa_la_mas_reciente_y_cuenta_las_demas(self):
        from .models import ReporteLesion
        from .services import justificacion_por_restriccion
        hoy = timezone.localdate()
        comun = dict(jugador=self.tomas, estado=ReporteLesion.Estado.VALIDADO, reportado_por=self.entrenador)
        vieja = ReporteLesion.objects.create(tipo=ReporteLesion.Tipo.LESION, descripcion="Lesión antigua",
                                             fecha_inicio=hoy - timedelta(days=40), fecha_fin=None, **comun)
        nueva = ReporteLesion.objects.create(tipo=ReporteLesion.Tipo.LESION, descripcion="Esguince de tobillo",
                                             fecha_inicio=hoy, fecha_fin=hoy + timedelta(days=7), **comun)
        texto = justificacion_por_restriccion([vieja, nueva])
        self.assertTrue(texto.startswith("Lesión: Esguince de tobillo (hasta"))
        self.assertIn("(+1 restricción más)", texto)
        self.assertNotIn("Lesión antigua", texto)
