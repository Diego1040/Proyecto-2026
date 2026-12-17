"""
Observaciones del profe (1 de diciembre) sobre nóminas:
- Mostrar las alertas de salud (ej. asma) de cada jugador.
- No dejar elegir jugadores con lesión o licencia vigente en la fecha del partido.
- No dejar elegir jugadores con asistencia baja.
- Botones para seleccionar todos / los primeros 12.
- Lugar estandarizado con "Otro".
"""
from datetime import date, time, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from usuarios.models import AlertaSalud, Categoria, Jugador

from .models import Asistencia, Entrenamiento, Evento, Nomina, PerfilEntrenador, ReporteLesion
from .services import LUGAR_OTRO, LUGARES_PARTIDO, candidatos_nomina

RUTS = ["23100001-1", "23100002-K", "23100003-8", "23100004-6", "23100005-4", "23100006-2"]


class NominaObservacionesTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.entrenador = get_user_model().objects.create_user(rut="33333333-3", password="Ayllu.Demo2026")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)
        cls.jugadores = [
            Jugador.objects.create(
                rut=rut, nombres=f"Jugador{i}", apellidos=f"Prueba{i}",
                fecha_nacimiento=date(2012, 1, i + 1), rama=Categoria.Rama.VARONES,
                estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
            )
            for i, rut in enumerate(RUTS)
        ]
        cls.lesionado = cls.jugadores[0]

    def setUp(self):
        self.hoy = timezone.localdate()
        self.client.force_login(self.entrenador)

    def lesion(self, *, inicio, fin, estado=ReporteLesion.Estado.VALIDADO, tipo=ReporteLesion.Tipo.LICENCIA):
        return ReporteLesion.objects.create(
            jugador=self.lesionado, tipo=tipo, descripcion="Esguince de tobillo",
            fecha_inicio=inicio, fecha_fin=fin, estado=estado, reportado_por=self.entrenador,
        )

    def enviar(self, jugadores, fecha, **extra):
        datos = {
            "categoria": self.u15.pk, "titulo": "Ayllu vs Arica", "fecha": fecha.isoformat(),
            "lugar_tipo": LUGARES_PARTIDO[0], "jugadores": [j.pk for j in jugadores],
        }
        datos.update(extra)
        return self.client.post(reverse("deportivo:nueva_nomina"), datos, follow=True)

    # ---------- Lesión vigente en la fecha del partido ----------
    def test_lesion_hasta_el_dia_del_partido_lo_deja_no_disponible(self):
        partido = self.hoy + timedelta(days=5)
        self.lesion(inicio=self.hoy, fin=partido)
        disponibles = {c["jugador"].pk: c["disponible"] for c in candidatos_nomina(self.u15, partido)}
        self.assertFalse(disponibles[self.lesionado.pk])
        # El día siguiente al fin de la licencia sí puede jugar
        disponibles = {c["jugador"].pk: c["disponible"] for c in candidatos_nomina(self.u15, partido + timedelta(days=1))}
        self.assertTrue(disponibles[self.lesionado.pk])

    def test_lesion_que_empieza_antes_del_partido_tambien_cuenta(self):
        partido = self.hoy + timedelta(days=10)
        self.lesion(inicio=self.hoy + timedelta(days=8), fin=self.hoy + timedelta(days=12))
        candidato = next(c for c in candidatos_nomina(self.u15, partido) if c["jugador"] == self.lesionado)
        self.assertFalse(candidato["disponible"])

    def test_lesion_no_validada_no_bloquea(self):
        partido = self.hoy + timedelta(days=3)
        self.lesion(inicio=self.hoy, fin=partido, estado=ReporteLesion.Estado.PENDIENTE)
        candidato = next(c for c in candidatos_nomina(self.u15, partido) if c["jugador"] == self.lesionado)
        self.assertTrue(candidato["disponible"])

    def test_servidor_rechaza_lesionado_aunque_lo_envien(self):
        partido = self.hoy + timedelta(days=3)
        self.lesion(inicio=self.hoy, fin=partido)
        respuesta = self.enviar(self.jugadores, partido)
        self.assertFalse(Nomina.objects.exists())
        self.assertContains(respuesta, "no puede jugar el")

    def test_pantalla_separa_no_disponibles(self):
        partido = self.hoy + timedelta(days=3)
        self.lesion(inicio=self.hoy, fin=partido)
        respuesta = self.client.get(reverse("deportivo:nueva_nomina"),
                                    {"categoria": self.u15.pk, "fecha": partido.isoformat()})
        html = respuesta.content.decode()
        disponibles, no_disponibles = html.split("No disponibles para el", 1)
        self.assertNotIn("Prueba0, Jugador0", disponibles)
        self.assertIn("Prueba0, Jugador0", no_disponibles)
        self.assertIn("Licencia médica", no_disponibles)

    def test_partido_vinculado_fija_fecha_y_rechaza_discrepancia_antes_de_guardar(self):
        partido = Evento.objects.create(
            tipo=Evento.Tipo.PARTIDO, categoria=self.u15, titulo="Amistoso del calendario",
            fecha=self.hoy + timedelta(days=3), hora=time(18), lugar=LUGARES_PARTIDO[0],
            creado_por=self.entrenador,
        )
        self.lesion(inicio=self.hoy, fin=partido.fecha)
        fecha_distinta = partido.fecha + timedelta(days=1)
        url = reverse("deportivo:nueva_nomina")
        consulta = self.client.get(url, {"evento": partido.pk, "fecha": fecha_distinta.isoformat()})
        self.assertContains(consulta, 'id="fecha-partido" readonly')
        self.assertContains(consulta, "La fecha se toma del partido vinculado")
        self.assertEqual(consulta.context["fecha_partido"], partido.fecha)
        candidato = next(c for c in consulta.context["candidatos"] if c["jugador"] == self.lesionado)
        self.assertTrue(candidato["bloqueado_restriccion"])

        respuesta = self.enviar(self.jugadores, fecha_distinta, evento=partido.pk)
        self.assertIn("fecha", respuesta.context["errores_campo"])
        self.assertContains(respuesta, "La fecha de la nómina debe coincidir con la del partido")
        self.assertEqual(respuesta.context["fecha_partido"], partido.fecha)
        self.assertFalse(Nomina.objects.exists())

        self.enviar(self.jugadores[1:], partido.fecha, evento=partido.pk)
        nomina = Nomina.objects.get()
        self.assertEqual((nomina.evento_id, nomina.fecha), (partido.pk, partido.fecha))

    def test_nomina_sin_partido_conserva_fecha_editable(self):
        fecha = self.hoy + timedelta(days=4)
        url = reverse("deportivo:nueva_nomina")
        consulta = self.client.get(url, {"categoria": self.u15.pk, "fecha": fecha.isoformat()})
        self.assertContains(consulta, 'id="fecha-partido" required')
        self.enviar(self.jugadores, fecha)
        nomina = Nomina.objects.get()
        self.assertEqual((nomina.evento_id, nomina.fecha), (None, fecha))

    # ---------- Asistencia baja ----------
    @override_settings(AYLLU_ASISTENCIA_MINIMA_NOMINA=50)
    def test_asistencia_bajo_el_minimo_no_disponible(self):
        flojo = self.jugadores[1]
        for dias, estado in [(2, "AUSENTE"), (3, "AUSENTE"), (4, "PRESENTE")]:
            e = Entrenamiento.objects.create(categoria=self.u15, nombre="Técnico", duracion=90,
                                             fecha=self.hoy - timedelta(days=dias), creado_por=self.entrenador)
            Asistencia.objects.create(entrenamiento=e, jugador=flojo, estado=estado, registrado_por=self.entrenador)
        candidato = next(c for c in candidatos_nomina(self.u15) if c["jugador"] == flojo)
        self.assertEqual(candidato["asistencia"], 33)
        self.assertFalse(candidato["disponible"])
        respuesta = self.enviar(self.jugadores[1:], self.hoy + timedelta(days=3))
        self.assertFalse(Nomina.objects.exists())
        self.assertContains(respuesta, "33% de asistencia")
        # Sin registros de asistencia no se bloquea (jugador nuevo)
        nuevo = next(c for c in candidatos_nomina(self.u15) if c["jugador"] == self.jugadores[2])
        self.assertIsNone(nuevo["asistencia"])
        self.assertTrue(nuevo["disponible"])

    # ---------- Alertas de salud ----------
    def test_muestra_alertas_de_salud(self):
        AlertaSalud.objects.create(jugador=self.jugadores[3], tipo="Asma", descripcion="Usa inhalador", activa=True)
        respuesta = self.client.get(reverse("deportivo:nueva_nomina"), {"categoria": self.u15.pk})
        self.assertContains(respuesta, "⚠ Asma")

    # ---------- Selección rápida ----------
    def test_botones_de_seleccion(self):
        respuesta = self.client.get(reverse("deportivo:nueva_nomina"), {"categoria": self.u15.pk})
        self.assertContains(respuesta, "Seleccionar todos")
        self.assertContains(respuesta, "Completar con los primeros resultados")
        self.assertContains(respuesta, "Quitar selección")

    # ---------- Lugar estandarizado ----------
    def test_lugar_de_la_lista(self):
        self.enviar(self.jugadores[1:], self.hoy + timedelta(days=3))
        self.assertEqual(Nomina.objects.get().lugar, LUGARES_PARTIDO[0])

    def test_lugar_otro_exige_texto(self):
        partido = self.hoy + timedelta(days=3)
        respuesta = self.enviar(self.jugadores[1:], partido, lugar_tipo=LUGAR_OTRO, lugar_otro="  ")
        self.assertFalse(Nomina.objects.exists())
        self.assertContains(respuesta, "Escribe el lugar del partido")
        self.enviar(self.jugadores[1:], partido, lugar_tipo=LUGAR_OTRO, lugar_otro="Cancha Tucapel")
        self.assertEqual(Nomina.objects.get().lugar, "Cancha Tucapel")

    def test_lugar_inventado_se_rechaza(self):
        self.enviar(self.jugadores[1:], self.hoy + timedelta(days=3), lugar_tipo="Estadio Nacional")
        self.assertFalse(Nomina.objects.exists())
