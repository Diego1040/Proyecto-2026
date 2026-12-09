from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone


from finanzas.models import Beca, Cuota

from usuarios.models import Auditoria, Categoria, Jugador, Apoderado, ApoderadoJugador

from .models import Asistencia, Entrenamiento, PerfilEntrenador, Evento, ReporteLesion


class AsistenciaTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()

        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.u13 = Categoria.objects.get(nombre="U13 Damas")

        cls.entrenador = Usuario.objects.create_user(rut="33333333-3", password="clave-segura-123")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        perfil = PerfilEntrenador.objects.create(usuario=cls.entrenador)
        perfil.categorias.add(cls.u15)

        cls.secretaria = Usuario.objects.create_user(rut="22222222-2", password="clave-segura-123")
        cls.secretaria.groups.add(Group.objects.get_or_create(name="Administración")[0])

        cls.otro = Usuario.objects.create_user(rut="11111111-1", password="clave-segura-123")

        cls.tomas = Jugador.objects.create(
            rut="22333444-K", nombres="Tomas", apellidos="Vergara",
            fecha_nacimiento=date(2012, 2, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
        )
        cls.pendiente = Jugador.objects.create(
            rut="22444555-5", nombres="Martin", apellidos="Vergara",
            fecha_nacimiento=date(2012, 12, 20), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.PENDIENTE, categoria_actual=cls.u15,
        )

    def crear_entrenamiento(self, fecha=None, categoria=None):
        return Entrenamiento.objects.create(
            categoria=categoria or self.u15,
            nombre="Técnico",
            duracion=90,
            fecha=fecha or timezone.localdate(),
            creado_por=self.entrenador,
        )

    def test_panel_ofrece_acceso_a_entrenamientos(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("panel"))
        self.assertContains(respuesta, reverse("deportivo:entrenamientos"))

    def test_usuario_sin_rol_no_entra(self):
        self.client.force_login(self.otro)
        respuesta = self.client.get(reverse("deportivo:entrenamientos"))
        self.assertEqual(respuesta.status_code, 302)
        self.assertNotEqual(respuesta.url, reverse("deportivo:entrenamientos"))

    def test_entrenador_crea_entrenamiento_de_su_categoria(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), {
            "categoria_id": self.u15.pk, "nombre": "Táctico",
            "fecha": (timezone.localdate() + timedelta(days=1)).isoformat(), "duracion": 60,
            # CAMBIO (HU-06): campos obligatorios de la planificacion
            "hora_inicio": "18:30", "objetivo": "Defensa en zona",
            "responsable_id": self.entrenador.pk,
        })
        self.assertTrue(Entrenamiento.objects.filter(categoria=self.u15, creado_por=self.entrenador).exists())

    def test_no_crea_entrenamiento_con_datos_vacios(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), {
            "categoria_id": self.u15.pk, "nombre": "",
            "fecha": "", "duracion": "",
        })
        self.assertFalse(Entrenamiento.objects.exists())

    def test_entrenador_no_crea_en_categoria_ajena(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), {
            "categoria_id": self.u13.pk, "nombre": "X",
            "fecha": timezone.localdate().isoformat(), "duracion": 60,
        })
        self.assertFalse(Entrenamiento.objects.filter(categoria=self.u13).exists())

    def test_entrenador_no_ve_entrenamiento_de_categoria_ajena(self):
        ajeno = self.crear_entrenamiento(categoria=self.u13)
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:tomar_asistencia", args=[ajeno.pk]))
        self.assertEqual(respuesta.status_code, 404)

    def test_lista_solo_muestra_jugadores_activos(self):
        e = self.crear_entrenamiento()
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:tomar_asistencia", args=[e.pk]))
        self.assertContains(respuesta, "Tomas")
        self.assertNotContains(respuesta, "Martin")

    def test_registra_asistencia_con_fecha_y_usuario(self):
        e = self.crear_entrenamiento()
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:tomar_asistencia", args=[e.pk]), {
            f"estado_{self.tomas.pk}": "AUSENTE",
        })
        asistencia = Asistencia.objects.get(entrenamiento=e, jugador=self.tomas)
        self.assertEqual(asistencia.estado, "AUSENTE")
        self.assertEqual(asistencia.registrado_por, self.entrenador)
        self.assertIsNotNone(asistencia.registrado_en)

    def test_no_registra_jugador_pendiente_aunque_lo_envien(self):
        e = self.crear_entrenamiento()
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:tomar_asistencia", args=[e.pk]), {
            f"estado_{self.pendiente.pk}": "PRESENTE",
        })
        self.assertFalse(Asistencia.objects.filter(jugador=self.pendiente).exists())

    def test_entrenador_no_modifica_despues_de_48_horas(self):
        e = self.crear_entrenamiento(fecha=timezone.localdate() - timedelta(days=4))
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:tomar_asistencia", args=[e.pk]), {
            f"estado_{self.tomas.pk}": "PRESENTE",
        })
        self.assertFalse(Asistencia.objects.filter(entrenamiento=e).exists())

    def test_administracion_modifica_antigua_solo_con_motivo(self):
        e = self.crear_entrenamiento(fecha=timezone.localdate() - timedelta(days=4))
        self.client.force_login(self.secretaria)
        url = reverse("deportivo:tomar_asistencia", args=[e.pk])

        self.client.post(url, {f"estado_{self.tomas.pk}": "PRESENTE"})
        self.assertFalse(Asistencia.objects.filter(entrenamiento=e).exists())

        self.client.post(url, {
            f"estado_{self.tomas.pk}": "PRESENTE",
            "motivo": "El entrenador avisó que sí asistió",
        })
        asistencia = Asistencia.objects.get(entrenamiento=e)
        self.assertEqual(asistencia.motivo_modificacion, "El entrenador avisó que sí asistió")
        self.assertTrue(
            Auditoria.objects.filter(accion="ASISTENCIA_MODIFICADA_FUERA_DE_PLAZO").exists()
        )

    def test_apoderado_ve_asistencia_del_mes(self):
        from usuarios.models import Apoderado, ApoderadoJugador

        apoderado = Apoderado.objects.create(
            usuario=self.otro, rut="11111111-1",
            nombres="Carolina", apellidos="Vergara", telefono="1",
        )
        ApoderadoJugador.objects.create(
            apoderado=apoderado, jugador=self.tomas, parentesco="Madre",
            es_principal=True, puede_gestionar=True, activo=True,
        )

        for estado in ["PRESENTE", "PRESENTE", "PRESENTE", "AUSENTE"]:
            e = self.crear_entrenamiento()
            Asistencia.objects.create(
                entrenamiento=e, jugador=self.tomas,
                estado=estado, registrado_por=self.entrenador,
            )

        self.client.force_login(self.otro)
        self.assertContains(self.client.get(reverse("panel")), reverse("perfil_apoderado"))
        respuesta = self.client.get(reverse("perfil_apoderado"))
        self.assertContains(respuesta, "75%")



# >>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>
# NUEVO (HU-06) - Miguel: pruebas de la planificacion
# >>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>
class PlanificacionTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()
        grupo = Group.objects.get_or_create(name="Entrenador")[0]

        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.u13 = Categoria.objects.get(nombre="U13 Damas")

        cls.entrenador = Usuario.objects.create_user(rut="33333333-3", password="clave-segura-123")
        cls.entrenador.groups.add(grupo)
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)

        cls.ayudante = Usuario.objects.create_user(rut="44444444-4", password="clave-segura-123")
        cls.ayudante.groups.add(grupo)
        PerfilEntrenador.objects.create(usuario=cls.ayudante).categorias.add(cls.u15)

        cls.otro_entrenador = Usuario.objects.create_user(rut="55555555-5", password="clave-segura-123")
        cls.otro_entrenador.groups.add(grupo)
        PerfilEntrenador.objects.create(usuario=cls.otro_entrenador).categorias.add(cls.u13)

        cls.secretaria = Usuario.objects.create_user(rut="22222222-2", password="clave-segura-123")
        cls.secretaria.groups.add(Group.objects.get_or_create(name="Administración")[0])

        # Solo se planifica en categorías con jugadores activos
        for rut, categoria, rama in (("23100011-9", cls.u15, Categoria.Rama.VARONES),
                                     ("23100012-7", cls.u13, Categoria.Rama.DAMAS)):
            Jugador.objects.create(rut=rut, nombres="Jugador", apellidos="Prueba", fecha_nacimiento=date(2012, 1, 1),
                                   rama=rama, estado=Jugador.Estado.ACTIVO, categoria_actual=categoria)

    def datos(self, **cambios):
        base = {
            "categoria_id": self.u15.pk,
            "nombre": "Técnico",
            "fecha": (timezone.localdate() + timedelta(days=2)).isoformat(),
            "hora_inicio": "18:30",
            "duracion": 90,
            "objetivo": "Defensa en zona",
            "responsable_id": self.entrenador.pk,
        }
        base.update(cambios)
        return base

    def crear(self, fecha=None):
        return Entrenamiento.objects.create(
            categoria=self.u15, nombre="Técnico", duracion=90,
            fecha=fecha or timezone.localdate() + timedelta(days=2),
            hora_inicio="18:30", objetivo="Defensa en zona",
            responsable=self.entrenador, creado_por=self.entrenador,
        )

    def test_calendario_refleja_alta_y_edicion_sin_duplicar_eventos(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), self.datos())
        sesion = Entrenamiento.objects.get()
        ficha = reverse("deportivo:editar_planificacion", args=[sesion.pk])
        calendario = reverse("deportivo:calendario")
        respuesta = self.client.get(calendario)
        self.assertContains(respuesta, "<h3>Técnico</h3>", count=1, html=True)
        self.assertContains(respuesta, ficha)
        self.assertContains(respuesta, "18:30 hrs")
        self.assertNotContains(respuesta, reverse("deportivo:eliminar_evento", args=[sesion.pk]))

        nueva_fecha = sesion.fecha + timedelta(days=1)
        self.client.post(ficha, self.datos(nombre="Transición", fecha=nueva_fecha, hora_inicio="19:45"))
        respuesta = self.client.get(calendario)
        self.assertContains(respuesta, "<h3>Transición</h3>", count=1, html=True)
        self.assertContains(respuesta, nueva_fecha.strftime("%d/%m/%Y"))
        self.assertContains(respuesta, "19:45 hrs")
        self.assertNotContains(respuesta, "18:30 hrs")
        self.assertNotContains(respuesta, "Técnico")
        self.assertNotContains(respuesta, "Defensa en zona")
        self.assertFalse(Evento.objects.exists())

    def test_planifica_con_fecha_hora_objetivo_y_responsable(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), self.datos())
        e = Entrenamiento.objects.get()
        self.assertEqual(e.hora_inicio.strftime("%H:%M"), "18:30")
        self.assertEqual(e.objetivo, "Defensa en zona")
        self.assertEqual(e.responsable, self.entrenador)

    def test_objetivo_y_hora_son_obligatorios(self):
        self.client.force_login(self.entrenador)
        for campo in ["objetivo", "hora_inicio"]:
            self.client.post(reverse("deportivo:entrenamientos"), self.datos(**{campo: ""}))
        self.assertFalse(Entrenamiento.objects.exists())

    def test_entrenador_solo_planifica_en_sus_categorias(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), self.datos(categoria_id=self.u13.pk))
        self.assertFalse(Entrenamiento.objects.exists())

    # --- Responsable automático (observación del docente) ---

    def test_entrenador_queda_como_responsable_automaticamente(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), self.datos(responsable_id=""))
        self.assertEqual(Entrenamiento.objects.get().responsable, self.entrenador)

    def test_entrenador_no_puede_poner_a_otro_como_responsable(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), self.datos(responsable_id=self.ayudante.pk))
        self.assertEqual(Entrenamiento.objects.get().responsable, self.entrenador)

    def test_entrenador_no_ve_la_lista_de_responsables(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:entrenamientos"))
        self.assertContains(respuesta, "Planificar entrenamiento")
        self.assertNotContains(respuesta, 'name="responsable_id"')

    def test_entrenador_al_editar_no_cambia_el_responsable(self):
        e = self.crear()
        e.responsable = self.ayudante
        e.save()
        self.client.force_login(self.entrenador)
        self.client.post(
            reverse("deportivo:editar_planificacion", args=[e.pk]),
            self.datos(objetivo="Rebote", responsable_id=self.entrenador.pk),
        )
        e.refresh_from_db()
        self.assertEqual(e.objetivo, "Rebote")
        self.assertEqual(e.responsable, self.ayudante)

    # --- Validaciones de la planificación (backend) ---

    def _no_crea(self, **cambios):
        self.client.force_login(self.entrenador)
        respuesta = self.client.post(reverse("deportivo:entrenamientos"), self.datos(**cambios), follow=True)
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Entrenamiento.objects.exists(), cambios)
        return respuesta

    def test_duracion_de_un_millon_no_se_guarda(self):
        respuesta = self._no_crea(duracion=1000000)
        self.assertContains(respuesta, "La duración debe estar entre 30 y 180 minutos.")

    def test_duracion_fuera_de_rango_o_no_numerica(self):
        for valor in [0, -5, 29, 181, "abc", "1e9", "9" * 5000]:
            self._no_crea(duracion=valor)

    def test_duracion_en_los_limites_si_se_guarda(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), self.datos(duracion=30, hora_inicio="10:00"))
        self.client.post(reverse("deportivo:entrenamientos"), self.datos(duracion=180, hora_inicio="15:00"))
        self.assertEqual(Entrenamiento.objects.count(), 2)

    def test_no_puede_terminar_despues_de_medianoche(self):
        respuesta = self._no_crea(hora_inicio="23:00", duracion=90)
        self.assertContains(respuesta, "debe terminar el mismo día")

    def test_fecha_y_hora_invalidas_no_rompen_el_sistema(self):
        self._no_crea(fecha="2026-02-31")
        self._no_crea(fecha="hola")
        self._no_crea(hora_inicio="25:99")

    def test_no_se_planifica_en_el_pasado_ni_muy_lejos(self):
        self._no_crea(fecha=(timezone.localdate() - timedelta(days=1)).isoformat())
        self._no_crea(fecha=(timezone.localdate() + timedelta(days=400)).isoformat())

    def test_textos_demasiado_largos(self):
        self._no_crea(nombre="x" * 101)
        self._no_crea(objetivo="x" * 501)

    def test_categoria_invalida_no_rompe_el_sistema(self):
        self._no_crea(categoria_id="")
        self._no_crea(categoria_id="abc")
        self._no_crea(categoria_id=self.u13.pk)  # no es de este entrenador

    def test_no_se_cruzan_dos_entrenamientos_de_la_misma_categoria(self):
        self.crear()  # 18:30 a 20:00
        self.client.force_login(self.entrenador)
        respuesta = self.client.post(
            reverse("deportivo:entrenamientos"), self.datos(hora_inicio="19:00"), follow=True,
        )
        self.assertContains(respuesta, "se cruza con ese horario")
        self.assertEqual(Entrenamiento.objects.count(), 1)
        # Justo después del anterior sí se puede
        self.client.post(reverse("deportivo:entrenamientos"), self.datos(hora_inicio="20:00"))
        self.assertEqual(Entrenamiento.objects.count(), 2)

    def test_no_se_cruzan_dos_categorias_del_mismo_entrenador(self):
        self.crear()
        PerfilEntrenador.objects.get(usuario=self.entrenador).categorias.add(self.u13)
        self.client.force_login(self.entrenador)
        url = reverse("deportivo:entrenamientos")

        respuesta = self.client.post(
            url, self.datos(categoria_id=self.u13.pk, hora_inicio="19:00"), follow=True,
        )
        self.assertIn(
            "El entrenador ya tiene un entrenamiento que se cruza con ese horario.",
            respuesta.context["errores_campo"]["hora_inicio"],
        )
        self.assertEqual(respuesta.context["previo"]["hora_inicio"], "19:00")
        self.assertEqual(Entrenamiento.objects.count(), 1)

        self.client.post(url, self.datos(categoria_id=self.u13.pk, hora_inicio="20:00"))
        self.assertTrue(Entrenamiento.objects.filter(
            categoria=self.u13, responsable=self.entrenador, hora_inicio="20:00",
        ).exists())

    def test_editar_no_permite_cruce_con_otra_categoria_del_mismo_entrenador(self):
        primera = self.crear()
        PerfilEntrenador.objects.get(usuario=self.entrenador).categorias.add(self.u13)
        self.client.force_login(self.entrenador)
        self.client.post(
            reverse("deportivo:entrenamientos"),
            self.datos(categoria_id=self.u13.pk, hora_inicio="20:00"),
        )
        segunda = Entrenamiento.objects.get(categoria=self.u13, fecha=primera.fecha)

        respuesta = self.client.post(
            reverse("deportivo:editar_planificacion", args=[segunda.pk]),
            self.datos(hora_inicio="19:00"),
        )
        self.assertIn(
            "El entrenador ya tiene un entrenamiento que se cruza con ese horario.",
            respuesta.context["errores_campo"]["hora_inicio"],
        )
        segunda.refresh_from_db()
        self.assertEqual(segunda.hora_inicio.strftime("%H:%M"), "20:00")

    def test_permite_mismo_horario_para_categorias_y_entrenadores_distintos(self):
        self.crear()
        self.client.force_login(self.otro_entrenador)
        self.client.post(
            reverse("deportivo:entrenamientos"),
            self.datos(categoria_id=self.u13.pk, responsable_id=self.otro_entrenador.pk),
        )
        self.assertTrue(Entrenamiento.objects.filter(
            categoria=self.u13, responsable=self.otro_entrenador, hora_inicio="18:30",
        ).exists())

    def test_editar_no_choca_consigo_mismo_y_valida_duracion(self):
        e = self.crear()
        self.client.force_login(self.entrenador)
        url = reverse("deportivo:editar_planificacion", args=[e.pk])
        self.client.post(url, self.datos(hora_inicio="18:45"))
        e.refresh_from_db()
        self.assertEqual(e.hora_inicio.strftime("%H:%M"), "18:45")
        self.client.post(url, self.datos(duracion=1000000))
        e.refresh_from_db()
        self.assertEqual(e.duracion, 90)

    def test_entrenador_no_mueve_un_entrenamiento_al_pasado(self):
        e = self.crear()
        self.client.force_login(self.entrenador)
        self.client.post(
            reverse("deportivo:editar_planificacion", args=[e.pk]),
            self.datos(fecha=(timezone.localdate() - timedelta(days=3)).isoformat()),
        )
        e.refresh_from_db()
        self.assertGreaterEqual(e.fecha, timezone.localdate())

    def test_formulario_tiene_limites_en_el_navegador(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:entrenamientos"))
        self.assertContains(respuesta, 'min="30" max="180"')
        self.assertContains(respuesta, 'maxlength="100"')
        self.assertContains(respuesta, 'maxlength="500"')

    def test_crear_queda_en_el_historial(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:entrenamientos"), self.datos())
        e = Entrenamiento.objects.get()
        self.assertTrue(Auditoria.objects.filter(
            accion="PLANIFICACION_CREADA", entidad_id=e.pk,
        ).exists())

    def test_editar_guarda_antes_y_despues(self):
        e = self.crear()
        self.client.force_login(self.entrenador)
        self.client.post(
            reverse("deportivo:editar_planificacion", args=[e.pk]),
            self.datos(objetivo="Tiro libre", hora_inicio="19:00"),
        )
        e.refresh_from_db()
        self.assertEqual(e.objetivo, "Tiro libre")

        registro = Auditoria.objects.get(accion="PLANIFICACION_MODIFICADA", entidad_id=e.pk)
        self.assertEqual(registro.detalle["objetivo"], {"antes": "Defensa en zona", "despues": "Tiro libre"})
        self.assertEqual(registro.detalle["hora_inicio"], {"antes": "18:30", "despues": "19:00"})
        self.assertEqual(registro.usuario, self.entrenador)

    def test_historial_se_ve_en_pantalla(self):
        e = self.crear()
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:editar_planificacion", args=[e.pk]), self.datos(objetivo="Tiro libre"))
        respuesta = self.client.get(reverse("deportivo:editar_planificacion", args=[e.pk]))
        self.assertContains(respuesta, "Tiro libre")
        self.assertContains(respuesta, "Defensa en zona")

    def test_entrenador_no_edita_entrenamiento_pasado(self):
        e = self.crear(fecha=timezone.localdate() - timedelta(days=1))
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:editar_planificacion", args=[e.pk]), self.datos(objetivo="Cambio"))
        e.refresh_from_db()
        self.assertEqual(e.objetivo, "Defensa en zona")

    def test_administracion_si_corrige_entrenamiento_pasado(self):
        e = self.crear(fecha=timezone.localdate() - timedelta(days=1))
        self.client.force_login(self.secretaria)
        self.client.post(
            reverse("deportivo:editar_planificacion", args=[e.pk]),
            self.datos(objetivo="Corregido", fecha=e.fecha.isoformat()),
        )
        e.refresh_from_db()
        self.assertEqual(e.objetivo, "Corregido")

    def test_entrenador_no_ve_planificacion_de_otra_categoria(self):
        e = self.crear()
        self.client.force_login(self.otro_entrenador)
        respuesta = self.client.get(reverse("deportivo:editar_planificacion", args=[e.pk]))
        self.assertEqual(respuesta.status_code, 404)

    def test_entrenamiento_con_asistencia_no_se_puede_borrar(self):
        from django.db.models import ProtectedError
        from usuarios.models import Jugador

        e = self.crear(fecha=timezone.localdate())
        jugador = Jugador.objects.create(
            rut="22333444-K", nombres="Tomas", apellidos="Vergara",
            fecha_nacimiento=date(2012, 2, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=self.u15,
        )
        Asistencia.objects.create(entrenamiento=e, jugador=jugador, estado="PRESENTE", registrado_por=self.entrenador)
        with self.assertRaises(ProtectedError):
            e.delete()

class CalendarioTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()

        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.u13 = Categoria.objects.get(nombre="U13 Damas")

        cls.entrenador = Usuario.objects.create_user(rut="33333333-3", password="clave-segura-123")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)

        cls.secretaria = Usuario.objects.create_user(rut="22222222-2", password="clave-segura-123")
        cls.secretaria.groups.add(Group.objects.get_or_create(name="Administración")[0])

        # Apoderada de Tomás (U15)
        cls.mama = Usuario.objects.create_user(rut="12345678-5", password="clave-segura-123")
        apoderada = Apoderado.objects.create(
            usuario=cls.mama, rut="12345678-5", nombres="Patricia",
            apellidos="Vergara", telefono="+56911111111",
        )
        tomas = Jugador.objects.create(
            rut="22333444-K", nombres="Tomas", apellidos="Vergara",
            fecha_nacimiento=date(2012, 2, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
        )
        ApoderadoJugador.objects.create(
            apoderado=apoderada, jugador=tomas, parentesco="MADRE", es_principal=True,
        )

        cls.otro = Usuario.objects.create_user(rut="11111111-1", password="clave-segura-123")

    def evento(self, categoria=None, dias=3, titulo="Partido"):
        return Evento.objects.create(
            tipo=Evento.Tipo.PARTIDO, titulo=titulo, categoria=categoria,
            fecha=timezone.localdate() + timedelta(days=dias), hora="10:00",
            lugar="Gimnasio Epicentro", creado_por=self.secretaria,
        )

    def datos(self, **cambios):
        base = {
            "tipo": "PARTIDO",
            "titulo": "Ayllu vs Arica",
            "categoria_id": self.u15.pk,
            "fecha": (timezone.localdate() + timedelta(days=5)).isoformat(),
            "hora": "11:00",
            "lugar": "Gimnasio Epicentro",
            "descripcion": "",
        }
        base.update(cambios)
        return base

    # ---------- consultar ----------

    def sesion(self, categoria, nombre, dias=0, hora="10:30"):
        return Entrenamiento.objects.create(
            categoria=categoria, nombre=nombre, objetivo="Objetivo reservado",
            fecha=timezone.localdate() + timedelta(days=dias), hora_inicio=hora,
            duracion=60, creado_por=self.secretaria,
        )

    def test_administracion_ve_ambas_categorias_y_filtra_la_agenda_ordenada(self):
        self.sesion(self.u15, "Sesión U15")
        self.sesion(self.u13, "Sesión U13")
        self.sesion(self.u13, "Sin hora", hora=None)
        self.sesion(self.u13, "Pasada", dias=-1)
        self.evento(self.u13, dias=0, titulo="Partido temprano")
        self.evento(dias=1, titulo="Actividad general")
        self.client.force_login(self.secretaria)
        url = reverse("deportivo:calendario")
        self.assertContains(self.client.get(url), "Sesión U15")
        respuesta = self.client.get(url, {"categoria": self.u13.pk})
        titulos = [entrada["titulo"] for entrada in respuesta.context["entradas"]]
        self.assertEqual(titulos, ["Partido temprano", "Sesión U13", "Sin hora", "Actividad general"])
        self.assertContains(respuesta, "Hora por definir")
        self.assertNotContains(respuesta, "Sesión U15")

    def test_entrenador_con_perfil_familiar_no_ve_planificacion_de_categoria_familiar(self):
        self.sesion(self.u15, "Sesión autorizada")
        ajena = self.sesion(self.u13, "Sesión restringida")
        # La cuenta puede consultar eventos U13 como apoderado y entrenar solo U15.
        self.mama.groups.add(Group.objects.get(name="Entrenador"))
        PerfilEntrenador.objects.create(usuario=self.mama).categorias.add(self.u15)
        Jugador.objects.filter(categoria_actual=self.u15).update(categoria_actual=self.u13)
        self.evento(self.u13, titulo="Partido familiar")
        self.client.force_login(self.mama)
        url = reverse("deportivo:calendario")
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "Sesión autorizada")
        self.assertNotContains(respuesta, "Sesión restringida")
        respuesta = self.client.get(url, {"categoria": self.u13.pk})
        self.assertContains(respuesta, "Partido familiar")
        self.assertNotContains(respuesta, "Ver planificación")
        self.assertEqual(self.client.get(reverse("deportivo:editar_planificacion", args=[ajena.pk])).status_code, 404)

    def test_jugador_apoderado_y_visitante_sin_acceso_a_ficha_tecnica(self):
        jugador = Jugador.objects.get(categoria_actual=self.u15)
        cuenta_jugador = get_user_model().objects.create_user(rut=jugador.rut)
        jugador.usuario = cuenta_jugador
        jugador.save(update_fields=["usuario"])
        sesion = self.sesion(self.u15, "Sesión privada")
        self.evento(self.u15, titulo="Partido familiar")
        self.evento(titulo="Evento general")
        ficha = reverse("deportivo:editar_planificacion", args=[sesion.pk])
        calendario = reverse("deportivo:calendario")
        for url in (ficha, calendario):
            self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")
        for cuenta in (self.mama, cuenta_jugador):
            with self.subTest(cuenta=cuenta.pk):
                self.client.force_login(cuenta)
                respuesta = self.client.get(calendario, {"categoria": self.u15.pk})
                self.assertContains(respuesta, "Partido familiar")
                self.assertContains(respuesta, "Evento general")
                self.assertNotContains(respuesta, "Sesión privada")
                self.assertNotContains(respuesta, "Objetivo reservado")
                self.assertNotContains(respuesta, ficha)
                self.assertRedirects(self.client.get(ficha), reverse("panel"))

    def test_panel_muestra_acceso_al_calendario(self):
        self.client.force_login(self.mama)
        respuesta = self.client.get(reverse("panel"))
        self.assertContains(respuesta, reverse("deportivo:calendario"))

    def test_apoderada_ve_eventos_de_su_categoria_y_del_club(self):
        self.evento(self.u15, titulo="Partido U15")
        self.evento(None, titulo="Aniversario del club")
        self.evento(self.u13, titulo="Partido U13")

        self.client.force_login(self.mama)
        respuesta = self.client.get(reverse("deportivo:calendario"))

        self.assertContains(respuesta, "Partido U15")
        self.assertContains(respuesta, "Aniversario del club")
        self.assertContains(respuesta, "Gimnasio Epicentro")
        self.assertNotContains(respuesta, "Partido U13")

    def test_no_muestra_eventos_pasados(self):
        self.evento(self.u15, dias=-1, titulo="Partido de ayer")
        self.client.force_login(self.mama)
        respuesta = self.client.get(reverse("deportivo:calendario"))
        self.assertNotContains(respuesta, "Partido de ayer")

    def test_filtro_por_categoria(self):
        self.evento(self.u15, titulo="Partido U15")
        self.evento(self.u13, titulo="Partido U13")

        self.client.force_login(self.secretaria)
        respuesta = self.client.get(reverse("deportivo:calendario"), {"categoria": self.u13.pk})

        self.assertContains(respuesta, "Partido U13")
        self.assertNotContains(respuesta, "Partido U15")

    def test_usuario_sin_perfil_solo_ve_eventos_del_club(self):
        self.evento(self.u15, titulo="Partido U15")
        self.evento(None, titulo="Aniversario del club")

        self.client.force_login(self.otro)
        respuesta = self.client.get(reverse("deportivo:calendario"))

        self.assertContains(respuesta, "Aniversario del club")
        self.assertNotContains(respuesta, "Partido U15")

    def test_sin_sesion_redirige_al_login(self):
        respuesta = self.client.get(reverse("deportivo:calendario"))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse("login"), respuesta.url)

    # ---------- publicar ----------

    def test_entrenador_publica_evento_de_su_categoria(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:calendario"), self.datos())

        evento = Evento.objects.get()
        self.assertEqual(evento.categoria, self.u15)
        self.assertEqual(evento.creado_por, self.entrenador)
        self.assertTrue(Auditoria.objects.filter(accion="EVENTO_CREADO", entidad_id=evento.pk).exists())

    def test_entrenador_no_publica_en_categoria_ajena(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:calendario"), self.datos(categoria_id=self.u13.pk))
        self.assertFalse(Evento.objects.exists())

    def test_entrenador_no_publica_para_todo_el_club(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:calendario"), self.datos(categoria_id=""))
        self.assertFalse(Evento.objects.exists())

    def test_administracion_publica_para_todo_el_club(self):
        self.client.force_login(self.secretaria)
        self.client.post(reverse("deportivo:calendario"), self.datos(categoria_id="", tipo="CLUB"))
        evento = Evento.objects.get()
        self.assertIsNone(evento.categoria)

    def test_apoderada_no_puede_publicar(self):
        self.client.force_login(self.mama)
        self.client.post(reverse("deportivo:calendario"), self.datos())
        self.assertFalse(Evento.objects.exists())

    def test_no_publica_con_datos_vacios(self):
        self.client.force_login(self.secretaria)
        self.client.post(reverse("deportivo:calendario"), self.datos(titulo="", lugar="", hora="", fecha=""))
        self.assertFalse(Evento.objects.exists())

    def test_no_publica_en_fecha_pasada(self):
        self.client.force_login(self.secretaria)
        ayer = (timezone.localdate() - timedelta(days=1)).isoformat()
        self.client.post(reverse("deportivo:calendario"), self.datos(fecha=ayer))
        self.assertFalse(Evento.objects.exists())

    # ---------- eliminar ----------

    def test_entrenador_no_elimina_evento_de_otro(self):
        evento = self.evento(self.u15)  # lo creó la secretaria
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:eliminar_evento", args=[evento.pk]))
        self.assertTrue(Evento.objects.filter(pk=evento.pk).exists())

    def test_administracion_elimina_y_queda_auditoria(self):
        evento = self.evento(self.u15)
        self.client.force_login(self.secretaria)
        self.client.post(reverse("deportivo:eliminar_evento", args=[evento.pk]))
        self.assertFalse(Evento.objects.filter(pk=evento.pk).exists())
        self.assertTrue(Auditoria.objects.filter(accion="EVENTO_ELIMINADO", entidad_id=evento.pk).exists())

# NUEVO (HU-09): nóminas de partido
from .models import Nomina, NominaJugador


@override_settings(AYLLU_MIN_JUGADORES_NOMINA=1)
class NominaTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()

        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.u13 = Categoria.objects.get(nombre="U13 Damas")

        cls.entrenador = Usuario.objects.create_user(rut="33333333-3", password="clave-segura-123")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)

        cls.secretaria = Usuario.objects.create_user(rut="22222222-2", password="clave-segura-123")
        cls.secretaria.groups.add(Group.objects.get_or_create(name="Administración")[0])

        cls.otro = Usuario.objects.create_user(rut="11111111-1", password="clave-segura-123")

        cls.tomas = Jugador.objects.create(
            rut="22333444-K", nombres="Tomas", apellidos="Vergara",
            fecha_nacimiento=date(2012, 2, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
        )
        cls.pendiente = Jugador.objects.create(
            rut="22444555-5", nombres="Martin", apellidos="Vergara",
            fecha_nacimiento=date(2012, 12, 20), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.PENDIENTE, categoria_actual=cls.u15,
        )
        cls.sofia = Jugador.objects.create(
            rut="21111222-0", nombres="Sofia", apellidos="Rojas",
            fecha_nacimiento=date(2014, 5, 5), rama=Categoria.Rama.DAMAS,
            estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u13,
        )

    def datos(self, **cambios):
        base = {
            "categoria": self.u15.pk,
            "titulo": "Ayllu vs Arica",
            "fecha": (timezone.localdate() + timedelta(days=3)).isoformat(),
            "lugar": "Gimnasio Epicentro",
            "jugadores": [self.tomas.pk],
        }
        base.update(cambios)
        return base

    def test_panel_ofrece_acceso_a_nominas(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("panel"))
        self.assertContains(respuesta, reverse("deportivo:nominas"))

    def test_usuario_sin_rol_no_entra(self):
        self.client.force_login(self.otro)
        respuesta = self.client.get(reverse("deportivo:nueva_nomina"))
        self.assertEqual(respuesta.status_code, 302)
        self.assertNotEqual(respuesta.url, reverse("deportivo:nueva_nomina"))

    def test_muestra_jugadores_activos_con_categoria_y_asistencia(self):
        # Tomás: 1 presente de 2 entrenamientos recientes = 50 %
        for estado in ["PRESENTE", "AUSENTE"]:
            e = Entrenamiento.objects.create(
                categoria=self.u15, nombre="Técnico", duracion=90,
                fecha=timezone.localdate() - timedelta(days=2), creado_por=self.entrenador,
            )
            Asistencia.objects.create(entrenamiento=e, jugador=self.tomas, estado=estado, registrado_por=self.entrenador)

        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:nueva_nomina"), {"categoria": self.u15.pk})

        self.assertContains(respuesta, "Vergara, Tomas")
        self.assertContains(respuesta, "U15 Varones")
        self.assertContains(respuesta, "50%")
        self.assertNotContains(respuesta, "Martin")  # pendiente, no activo

    def test_entrenador_genera_nomina_con_seleccion_manual(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.post(reverse("deportivo:nueva_nomina"), self.datos())

        nomina = Nomina.objects.get()
        self.assertRedirects(respuesta, reverse("deportivo:ver_nomina", args=[nomina.pk]), fetch_redirect_response=False)
        self.assertEqual(list(nomina.integrantes.values_list("jugador", flat=True)), [self.tomas.pk])
        self.assertTrue(Auditoria.objects.filter(accion="NOMINA_GENERADA", entidad_id=nomina.pk).exists())
        self.assertContains(self.client.get(respuesta.url), "generada con 1 jugador.")

    def test_nomina_con_dos_jugadores_muestra_plural(self):
        self.pendiente.estado = Jugador.Estado.ACTIVO
        self.pendiente.save(update_fields=["estado"])
        self.client.force_login(self.entrenador)
        respuesta = self.client.post(
            reverse("deportivo:nueva_nomina"),
            self.datos(jugadores=[self.tomas.pk, self.pendiente.pk]), follow=True,
        )
        self.assertContains(respuesta, "generada con 2 jugadores.")

    def test_no_genera_nomina_sin_jugadores(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:nueva_nomina"), self.datos(jugadores=[]))
        self.assertFalse(Nomina.objects.exists())

    def test_no_acepta_jugador_de_otra_categoria(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:nueva_nomina"), self.datos(jugadores=[self.tomas.pk, self.sofia.pk]))
        self.assertFalse(Nomina.objects.exists())

    def test_entrenador_no_genera_nomina_de_categoria_ajena(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:nueva_nomina"), self.datos(categoria=self.u13.pk, jugadores=[self.sofia.pk]))
        self.assertFalse(Nomina.objects.exists())

    def test_nomina_desde_partido_del_calendario(self):
        partido = Evento.objects.create(
            tipo=Evento.Tipo.PARTIDO, titulo="Ayllu vs Tacna", categoria=self.u15,
            fecha=timezone.localdate() + timedelta(days=5), hora="11:00",
            lugar="Coliseo", creado_por=self.secretaria,
        )
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:nueva_nomina"), {"evento": partido.pk})
        self.assertContains(respuesta, 'value="Ayllu vs Tacna"')

        respuesta = self.client.post(
            reverse("deportivo:nueva_nomina"),
            self.datos(evento=partido.pk, titulo=partido.titulo, fecha=partido.fecha.isoformat()),
        )
        nomina = Nomina.objects.get()
        self.assertRedirects(respuesta, reverse("deportivo:ver_nomina", args=[nomina.pk]))
        self.assertEqual((nomina.evento, nomina.fecha), (partido, partido.fecha))

    def test_pdf_de_la_nomina(self):
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:nueva_nomina"), self.datos())
        nomina = Nomina.objects.get()

        respuesta = self.client.get(reverse("deportivo:nomina_pdf", args=[nomina.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], "application/pdf")
        self.assertTrue(respuesta.content.startswith(b"%PDF"))

    def test_entrenador_no_ve_nomina_de_otra_categoria(self):
        nomina = Nomina.objects.create(
            categoria=self.u13, titulo="Partido U13", fecha=timezone.localdate(), creado_por=self.secretaria,
        )
        NominaJugador.objects.create(nomina=nomina, jugador=self.sofia)

        self.client.force_login(self.entrenador)
        self.assertEqual(self.client.get(reverse("deportivo:ver_nomina", args=[nomina.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("deportivo:nomina_pdf", args=[nomina.pk])).status_code, 404)

# FIN NUEVO (HU-09)

    def crear_cuotas_vencidas(self, jugador, periodos):
        for periodo in periodos:
            Cuota.objects.create(
                jugador=jugador,
                concepto="Mensualidad",
                periodo=periodo,
                monto=15000,
                fecha_vencimiento=periodo.replace(day=10),
                estado=Cuota.Estado.PENDIENTE,
            )

    def test_bloquea_nomina_con_dos_mensualidades_vencidas(self):
        self.crear_cuotas_vencidas(
            self.tomas,
            [date(2025, 1, 1), date(2025, 2, 1)],
        )

        self.client.force_login(self.entrenador)
        respuesta = self.client.post(
            reverse("deportivo:nueva_nomina"),
            self.datos(),
        )

        self.assertFalse(Nomina.objects.exists())
        self.assertEqual(respuesta.status_code, 200)


    def test_beca_completa_vigente_exime_del_bloqueo_por_morosidad(self):
        Beca.objects.create(
            jugador=self.tomas,
            fecha_inicio=timezone.localdate() - timedelta(days=30),
        )

        self.crear_cuotas_vencidas(
            self.tomas,
            [date(2025, 1, 1), date(2025, 2, 1)],
        )

        self.client.force_login(self.entrenador)
        respuesta = self.client.post(
            reverse("deportivo:nueva_nomina"),
            self.datos(),
        )

        self.assertEqual(Nomina.objects.count(), 1)
        self.assertRedirects(
            respuesta,
            reverse("deportivo:ver_nomina", args=[Nomina.objects.get().pk]),
        )

    def test_beca_vencida_no_exime_del_bloqueo_por_morosidad(self):
        Beca.objects.create(
            jugador=self.tomas,
            fecha_inicio=timezone.localdate() - timedelta(days=220),
        )

        self.crear_cuotas_vencidas(
            self.tomas,
            [date(2025, 1, 1), date(2025, 2, 1)],
        )

        self.client.force_login(self.entrenador)
        respuesta = self.client.post(
            reverse("deportivo:nueva_nomina"),
            self.datos(),
        )

        self.assertFalse(Nomina.objects.exists())
        self.assertEqual(respuesta.status_code, 200)


    def test_una_mensualidad_vencida_no_bloquea_nomina(self):
        self.crear_cuotas_vencidas(
            self.tomas,
            [date(2025, 1, 1)],
        )

        self.client.force_login(self.entrenador)
        respuesta = self.client.post(
            reverse("deportivo:nueva_nomina"),
            self.datos(),
        )

        self.assertEqual(Nomina.objects.count(), 1)
        self.assertEqual(respuesta.status_code, 302)




    def test_entrenador_ve_restriccion_sin_detalle_financiero(self):
        self.crear_cuotas_vencidas(
            self.tomas,
            [date(2025, 1, 1), date(2025, 2, 1)],
        )

        self.client.force_login(self.entrenador)

        respuesta = self.client.get(
            reverse("deportivo:nueva_nomina"),
            {"categoria": self.u15.pk},
        )

        self.assertEqual(respuesta.status_code, 200)

        candidato = next(
            c for c in respuesta.context["candidatos"]
            if c["jugador"].pk == self.tomas.pk
        )

        self.assertTrue(candidato["bloqueado_morosidad"])
        self.assertContains(respuesta, "No habilitado para nómina")
        self.assertContains(respuesta, "disabled")
        self.assertNotContains(respuesta, "30.000")


#HU-20
class HistorialNominasTest(TestCase):
    # Reutiliza los mismos usuarios y jugadores de NominaTest (sin repetir sus pruebas)
    setUpTestData = classmethod(NominaTest.setUpTestData.__func__)

    def crear(self, titulo, dias, categoria=None, jugador=None):
        nomina = Nomina.objects.create(
            categoria=categoria or self.u15, titulo=titulo,
            fecha=timezone.localdate() - timedelta(days=dias),
            lugar="Epicentro", creado_por=self.entrenador,
        )
        NominaJugador.objects.create(nomina=nomina, jugador=jugador or self.tomas, asistencia_porcentaje=80)
        return nomina

    def test_muestra_nominas_antiguas(self):
        self.crear("Partido del año pasado", 400)
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:nominas"))
        self.assertContains(respuesta, "Partido del año pasado")

    def test_filtra_por_fechas(self):
        self.crear("Partido antiguo", 60)
        self.crear("Partido reciente", 5)
        desde = (timezone.localdate() - timedelta(days=10)).isoformat()

        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:nominas"), {"desde": desde})

        self.assertContains(respuesta, "Partido reciente")
        self.assertNotContains(respuesta, "Partido antiguo")

    def test_busca_por_jugador_o_rival(self):
        self.crear("Ayllu vs Tacna", 5)
        self.crear("Ayllu vs Iquique", 6)

        self.client.force_login(self.entrenador)
        self.assertContains(self.client.get(reverse("deportivo:nominas"), {"q": "tacna"}), "Ayllu vs Tacna")
        self.assertNotContains(self.client.get(reverse("deportivo:nominas"), {"q": "tacna"}), "Ayllu vs Iquique")
        self.assertContains(self.client.get(reverse("deportivo:nominas"), {"q": "Vergara"}), "Ayllu vs Iquique")

    def test_entrenador_no_ve_historial_de_otra_categoria(self):
        self.crear("Partido U13", 5, categoria=self.u13, jugador=self.sofia)
        self.client.force_login(self.entrenador)
        self.assertNotContains(self.client.get(reverse("deportivo:nominas")), "Partido U13")

    def test_administracion_ve_todas(self):
        self.crear("Partido U13", 5, categoria=self.u13, jugador=self.sofia)
        self.crear("Partido U15", 5)
        self.client.force_login(self.secretaria)
        respuesta = self.client.get(reverse("deportivo:nominas"))
        self.assertContains(respuesta, "Partido U13")
        self.assertContains(respuesta, "Partido U15")

    def test_exporta_csv_con_filtros_y_auditoria(self):
        self.crear("Ayllu vs Tacna", 5)
        self.crear("Ayllu vs Iquique", 6)

        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:exportar_nominas"), {"q": "tacna"})
        contenido = respuesta.content.decode("utf-8-sig")

        self.assertEqual(respuesta["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("Ayllu vs Tacna", contenido)
        self.assertIn("22333444-K", contenido)
        self.assertNotIn("Iquique", contenido)
        self.assertTrue(Auditoria.objects.filter(accion="NOMINAS_EXPORTADAS").exists())

    def test_usuario_sin_rol_no_exporta(self):
        self.client.force_login(self.otro)
        respuesta = self.client.get(reverse("deportivo:exportar_nominas"))
        self.assertEqual(respuesta.status_code, 302)
# HU-20

class LesionTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()

        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.u13 = Categoria.objects.get(nombre="U13 Damas")

        cls.entrenador = Usuario.objects.create_user(rut="33333333-3", password="clave-segura-123")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)

        cls.entrenador_u13 = Usuario.objects.create_user(rut="55555555-5", password="clave-segura-123")
        cls.entrenador_u13.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador_u13).categorias.add(cls.u13)

        # Apoderada de Tomás (U15)
        cls.mama = Usuario.objects.create_user(rut="12345678-5", password="clave-segura-123")
        apoderada = Apoderado.objects.create(
            usuario=cls.mama, rut="12345678-5", nombres="Patricia",
            apellidos="Vergara", telefono="+56911111111",
        )
        cls.tomas = Jugador.objects.create(
            rut="22333444-K", nombres="Tomas", apellidos="Vergara",
            fecha_nacimiento=date(2012, 2, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
        )
        ApoderadoJugador.objects.create(apoderado=apoderada, jugador=cls.tomas, parentesco="MADRE", es_principal=True)

        cls.sofia = Jugador.objects.create(
            rut="21111222-0", nombres="Sofia", apellidos="Rojas",
            fecha_nacimiento=date(2014, 5, 5), rama=Categoria.Rama.DAMAS,
            estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u13,
        )
        cls.otro = Usuario.objects.create_user(rut="11111111-1", password="clave-segura-123")

    def datos(self, **cambios):
        base = {
            "jugador_id": self.tomas.pk,
            "tipo": "LESION",
            "categoria_salud": "LESIONES",
            "subcategoria_salud": "ARTICULAR_LIGAMENTOSA",
            "temporalidad_salud": "AGUDA",
            "descripcion": "Evitar impacto durante 2 semanas.",
            "fecha_inicio": timezone.localdate().isoformat(),
            "fecha_fin": (timezone.localdate() + timedelta(days=14)).isoformat(),
        }
        base.update(cambios)
        return base

    def reporte(self, **cambios):
        datos = {
            "jugador": self.tomas, "tipo": "LESION", "descripcion": "Esguince",
            "fecha_inicio": timezone.localdate(), "reportado_por": self.mama,
        }
        datos.update(cambios)
        return ReporteLesion.objects.create(**datos)

    # ---------- reportar ----------

    def test_panel_ofrece_reportar_lesion_al_apoderado(self):
        self.client.force_login(self.mama)
        self.assertContains(self.client.get(reverse("panel")), reverse("deportivo:mis_lesiones"))

    def test_apoderada_reporta_y_queda_pendiente(self):
        self.client.force_login(self.mama)
        self.client.post(reverse("deportivo:mis_lesiones"), self.datos())

        reporte = ReporteLesion.objects.get()
        self.assertEqual(reporte.estado, ReporteLesion.Estado.PENDIENTE)
        self.assertEqual(reporte.reportado_por, self.mama)
        auditoria = Auditoria.objects.get(accion="LESION_REPORTADA")
        self.assertNotIn("Esguince", str(auditoria.detalle))  # no guarda datos de salud

    def test_no_reporta_jugador_ajeno(self):
        self.client.force_login(self.mama)
        self.client.post(reverse("deportivo:mis_lesiones"), self.datos(jugador_id=self.sofia.pk))
        self.assertFalse(ReporteLesion.objects.exists())

    def test_no_reporta_con_datos_vacios_o_fechas_invertidas(self):
        self.client.force_login(self.mama)
        self.client.post(reverse("deportivo:mis_lesiones"), self.datos(descripcion=""))
        ayer = (timezone.localdate() - timedelta(days=1)).isoformat()
        self.client.post(reverse("deportivo:mis_lesiones"), self.datos(fecha_fin=ayer))
        self.assertFalse(ReporteLesion.objects.exists())

    def test_reporte_invalido_conserva_campos_y_permite_corregir(self):
        self.client.force_login(self.mama)
        ruta = reverse("deportivo:mis_lesiones")
        datos = self.datos(fecha_fin="2000-01-01", descripcion="Reposo <breve>")
        respuesta = self.client.post(ruta, datos)
        self.assertContains(respuesta, "La fecha de término no puede ser anterior")
        self.assertContains(respuesta, "Reposo &lt;breve&gt;</textarea>")
        self.assertContains(respuesta, 'value="2000-01-01"')
        self.assertContains(respuesta, 'value="LESION" selected')
        self.assertNotContains(respuesta, self.sofia.apellidos)
        self.assertFalse(ReporteLesion.objects.exists())
        datos["fecha_fin"] = datos["fecha_inicio"]
        self.assertRedirects(self.client.post(ruta, datos), f"{ruta}?vista=historial")
        self.assertEqual(ReporteLesion.objects.count(), 1)

    def test_usuario_sin_jugadores_no_entra(self):
        self.client.force_login(self.otro)
        respuesta = self.client.get(reverse("deportivo:mis_lesiones"))
        self.assertRedirects(respuesta, reverse("panel"), target_status_code=302)
        self.assertRedirects(self.client.get(reverse("panel")), reverse("inicio"))

    # ---------- validar ----------

    def test_entrenador_ve_reportes_de_su_categoria(self):
        self.reporte()
        self.reporte(jugador=self.sofia, descripcion="Tendinitis")
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:revisar_lesiones"))
        self.assertContains(respuesta, "Esguince")
        self.assertNotContains(respuesta, "Tendinitis")

    def test_entrenador_valida_sin_cambiar_asistencia(self):
        reporte = self.reporte()
        entrenamiento = Entrenamiento.objects.create(
            categoria=self.u15, nombre="Técnico", duracion=90,
            fecha=timezone.localdate(), creado_por=self.entrenador,
        )
        asistencia = Asistencia.objects.create(
            entrenamiento=entrenamiento, jugador=self.tomas,
            estado=Asistencia.Estado.AUSENTE, registrado_por=self.entrenador,
        )

        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:revisar_lesiones"), {"reporte_id": reporte.pk, "decision": "VALIDADO"})

        reporte.refresh_from_db()
        asistencia.refresh_from_db()
        self.assertEqual(reporte.estado, ReporteLesion.Estado.VALIDADO)
        self.assertEqual(reporte.revisado_por, self.entrenador)
        self.assertEqual(asistencia.estado, Asistencia.Estado.AUSENTE)  # no justifica automáticamente
        self.assertTrue(Auditoria.objects.filter(accion="LESION_VALIDADO", entidad_id=reporte.pk).exists())

    def test_rechazo_exige_motivo(self):
        reporte = self.reporte()
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:revisar_lesiones"), {"reporte_id": reporte.pk, "decision": "RECHAZADO"})
        reporte.refresh_from_db()
        self.assertEqual(reporte.estado, ReporteLesion.Estado.PENDIENTE)

        self.client.post(reverse("deportivo:revisar_lesiones"), {
            "reporte_id": reporte.pk, "decision": "RECHAZADO", "comentario": "Falta certificado",
        })
        reporte.refresh_from_db()
        self.assertEqual(reporte.estado, ReporteLesion.Estado.RECHAZADO)

    def test_entrenador_no_revisa_otra_categoria(self):
        reporte = self.reporte()
        self.client.force_login(self.entrenador_u13)
        respuesta = self.client.post(reverse("deportivo:revisar_lesiones"), {"reporte_id": reporte.pk, "decision": "VALIDADO"})
        self.assertEqual(respuesta.status_code, 404)
        reporte.refresh_from_db()
        self.assertEqual(reporte.estado, ReporteLesion.Estado.PENDIENTE)

    def test_apoderada_no_puede_revisar(self):
        self.client.force_login(self.mama)
        respuesta = self.client.get(reverse("deportivo:revisar_lesiones"))
        self.assertEqual(respuesta.status_code, 302)

    def test_nomina_avisa_lesion_validada_sin_excluir(self):
        self.reporte(estado=ReporteLesion.Estado.VALIDADO)
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:nueva_nomina"), {"categoria": self.u15.pk})
        self.assertContains(respuesta, "Vergara, Tomas")
        self.assertContains(respuesta, "Lesión")
# HU-08 FIN