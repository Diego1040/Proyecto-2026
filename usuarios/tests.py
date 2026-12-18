"""
Pruebas de las reglas de negocio ya implementadas.

Ejecutar con:
    python manage.py test usuarios
"""
from datetime import date

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .models import Categoria, Jugador, ReglaCategoria, Usuario
from .services import calcular_edad, calcular_edad_deportiva, obtener_categoria_automatica
from .validators import normalizar_rut, validar_rut

TEMPORADA = 2026

class ValidadorRutTest(TestCase):
    def test_normaliza_puntos_guiones_y_minusculas(self):
        self.assertEqual(normalizar_rut("12.345.678-5"), "12345678-5")
        self.assertEqual(normalizar_rut("123456785"), "12345678-5")
        self.assertEqual(normalizar_rut("12.345.678-k"), "12345678-K")

    def test_acepta_rut_valido(self):
        validar_rut("12345678-5")

    def test_acepta_digito_verificador_k(self):
        validar_rut("20347119-K")

    def test_rechaza_digito_verificador_incorrecto(self):
        with self.assertRaises(ValidationError):
            validar_rut("12345678-9")

    def test_rechaza_texto_sin_formato_de_rut(self):
        with self.assertRaises(ValidationError):
            validar_rut("no-soy-un-rut")


class CalculoEdadTest(TestCase):
    def test_descuenta_el_anio_si_aun_no_cumple(self):
        edad = calcular_edad(
            date(2012, 12, 31),
            fecha_referencia=date(2026, 6, 1),
        )
        self.assertEqual(edad, 13)

    def test_cuenta_el_anio_el_mismo_dia_del_cumpleanios(self):
        edad = calcular_edad(
            date(2012, 6, 1),
            fecha_referencia=date(2026, 6, 1),
        )
        self.assertEqual(edad, 14)

    def test_rechaza_fecha_futura(self):
        with self.assertRaises(ValidationError):
            calcular_edad(
                date(2030, 1, 1),
                fecha_referencia=date(2026, 6, 1),
            )


class AsignacionCategoriaTest(TestCase):
    """
    Verifica el motor de categorias sobre las categorias reales
    que carga el comando cargar_categorias.
    """

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", temporada=TEMPORADA, verbosity=0)

    def categoria_de(self, fecha_nacimiento, rama):
        return obtener_categoria_automatica(
            fecha_nacimiento=fecha_nacimiento,
            rama=rama,
            temporada=TEMPORADA,
            fecha_referencia=date(2026, 6, 1),
        )

    def test_menor_de_once_cae_en_categoria_mixta(self):
        categoria = self.categoria_de(date(2015, 3, 10), Categoria.Rama.DAMAS)
        self.assertEqual(categoria.nombre, "U11 Mixto")

    def test_jugadora_de_catorce_cae_en_u15_damas(self):
        categoria = self.categoria_de(date(2012, 3, 10), Categoria.Rama.DAMAS)
        self.assertEqual(categoria.nombre, "U15 Damas")

    def test_jugador_de_catorce_cae_en_u15_varones(self):
        categoria = self.categoria_de(date(2012, 3, 10), Categoria.Rama.VARONES)
        self.assertEqual(categoria.nombre, "U15 Varones")

    def test_adulto_cae_en_todo_competidor(self):
        categoria = self.categoria_de(date(1995, 3, 10), Categoria.Rama.VARONES)
        self.assertEqual(categoria.nombre, "Todo Competidor Varones")

    def test_sin_regla_aplicable_devuelve_none(self):
        # Cuatro anios: por debajo del tramo minimo cargado.
        self.assertIsNone(
            self.categoria_de(date(2022, 3, 10), Categoria.Rama.VARONES)
        )

    def test_reglas_superpuestas_lanzan_error(self):
        duplicada = Categoria.objects.create(
            nombre="U15 Damas (duplicada)",
            rama=Categoria.Rama.DAMAS,
            orden=99,
        )
        ReglaCategoria.objects.create(
            categoria=duplicada,
            edad_min=14,
            edad_max=15,
            temporada=TEMPORADA,
        )

        with self.assertRaises(ValidationError):
            self.categoria_de(date(2012, 3, 10), Categoria.Rama.DAMAS)

    def test_rama_mixto_no_es_valida_para_un_jugador(self):
        with self.assertRaises(ValidationError):
            self.categoria_de(date(2012, 3, 10), Categoria.Rama.MIXTO)

    # NUEVO AGREGADO

    def test_edad_deportiva_es_por_anio_de_nacimiento(self):
        self.assertEqual(calcular_edad_deportiva(date(2012, 1, 1), 2026), 14)
        self.assertEqual(calcular_edad_deportiva(date(2012, 12, 31), 2026), 14)

    def test_nacido_en_diciembre_queda_con_los_de_su_anio(self):
        categoria = self.categoria_de(date(2012, 12, 20), Categoria.Rama.VARONES)
        self.assertEqual(categoria.nombre, "U15 Varones")

    def test_misma_categoria_todo_el_anio_de_nacimiento(self):
        enero = self.categoria_de(date(2013, 1, 5), Categoria.Rama.DAMAS)
        diciembre = self.categoria_de(date(2013, 12, 20), Categoria.Rama.DAMAS)
        self.assertEqual(enero, diciembre)
        self.assertEqual(enero.nombre, "U13 Damas")

    def test_fecha_nacimiento_futura_lanza_error(self):
        with self.assertRaises(ValidationError):
            self.categoria_de(date(2026, 12, 1), Categoria.Rama.DAMAS)

    def test_inicializacion_y_recarga_crean_solo_las_diez_categorias_vigentes(self):
        originales = list(Categoria.objects.values_list("pk", "nombre"))
        call_command("cargar_categorias", temporada=TEMPORADA, verbosity=0)
        self.assertEqual(list(Categoria.objects.values_list("pk", "nombre")), originales)
        self.assertEqual(Categoria.objects.count(), 10)
        self.assertEqual(Categoria.objects.filter(activa=True).count(), 10)
        self.assertEqual(ReglaCategoria.objects.filter(temporada=TEMPORADA, activa=True).count(), 10)
        self.assertFalse(Categoria.objects.filter(nombre="Todo Competidor Damas").exists())

    def test_categorias_femeninas_vigentes_y_adulta_sin_regla(self):
        for anio, nombre in ((2014, "U13 Damas"), (2012, "U15 Damas"), (2010, "U17 Damas")):
            with self.subTest(categoria=nombre):
                self.assertEqual(self.categoria_de(date(anio, 3, 10), Categoria.Rama.DAMAS).nombre, nombre)
        self.assertIsNone(self.categoria_de(date(1990, 3, 10), Categoria.Rama.DAMAS))

    def test_recarga_retiro_tc_damas_conserva_fichas_y_reglas_historicas(self):
        categoria = Categoria.objects.create(nombre="Todo Competidor Damas", rama="DAMAS", orden=11)
        regla_anterior = ReglaCategoria.objects.create(categoria=categoria, temporada=2025, edad_min=18)
        regla_actual = ReglaCategoria.objects.create(categoria=categoria, temporada=TEMPORADA, edad_min=18)
        jugadora = Jugador.objects.create(
            rut="11111111-1", nombres="Ana", apellidos="Prueba", fecha_nacimiento=date(1990, 3, 10),
            rama="DAMAS", categoria_actual=categoria,
        )
        call_command("cargar_categorias", temporada=TEMPORADA, verbosity=0)
        categoria.refresh_from_db()
        regla_actual.refresh_from_db()
        regla_anterior.refresh_from_db()
        jugadora.refresh_from_db()
        self.assertFalse(categoria.activa)
        self.assertFalse(regla_actual.activa)
        self.assertTrue(regla_anterior.activa)
        self.assertEqual(jugadora.categoria_actual_id, categoria.pk)
        self.assertIsNone(self.categoria_de(jugadora.fecha_nacimiento, jugadora.rama))
        jugadora.telefono = "+56912345678"
        jugadora.full_clean()
        jugadora.save()
        with self.assertRaisesMessage(ValidationError, "No se puede asignar una categoría inactiva."):
            Jugador.objects.create(
                rut="22222222-2", nombres="Otra", apellidos="Prueba", fecha_nacimiento=date(1990, 3, 10),
                rama="DAMAS", categoria_actual=categoria,
            )

    def test_admin_rechaza_post_de_categoria_inactiva_y_preserva_selector_historico(self):
        categoria = Categoria.objects.create(nombre="Todo Competidor Damas", rama="DAMAS", orden=11)
        jugadora = Jugador.objects.create(
            rut="11111111-1", nombres="Ana", apellidos="Prueba", fecha_nacimiento=date(1990, 3, 10),
            rama="DAMAS", categoria_actual=categoria,
        )
        categoria.activa = False
        categoria.save(update_fields=["activa"])
        administrador = Usuario.objects.create_superuser(rut="99999999-9", password="ClaveSegura123!")
        self.client.force_login(administrador)
        alta = reverse("admin:usuarios_jugador_add")
        opciones = self.client.get(alta).context["adminform"].form.fields["categoria_actual"].queryset
        self.assertNotIn(categoria, opciones)
        respuesta = self.client.post(alta, {
            "rut": "22222222-2", "nombres": "Otra", "apellidos": "Prueba", "rama": "DAMAS",
            "fecha_nacimiento": "1990-03-10", "estado": "PENDIENTE", "procedencia": "INDEPENDIENTE",
            "categoria_actual": categoria.pk,
        })
        self.assertIn("categoria_actual", respuesta.context["adminform"].form.errors)
        self.assertFalse(Jugador.objects.filter(rut="22222222-2").exists())
        edicion = self.client.get(reverse("admin:usuarios_jugador_change", args=[jugadora.pk]))
        self.assertIn(categoria, edicion.context["adminform"].form.fields["categoria_actual"].queryset)

    def test_seis_y_siete_anios_caen_en_u7_mixto(self):
        # 2026 - 2020 = 6 y 2026 - 2019 = 7
        self.assertEqual(self.categoria_de(date(2020, 5, 1), Categoria.Rama.DAMAS).nombre, "U7 Mixto")
        self.assertEqual(self.categoria_de(date(2019, 5, 1), Categoria.Rama.VARONES).nombre, "U7 Mixto")

    def test_ocho_y_nueve_anios_caen_en_u9_mixto(self):
        # 2026 - 2018 = 8 y 2026 - 2017 = 9
        self.assertEqual(self.categoria_de(date(2018, 5, 1), Categoria.Rama.DAMAS).nombre, "U9 Mixto")
        self.assertEqual(self.categoria_de(date(2017, 5, 1), Categoria.Rama.VARONES).nombre, "U9 Mixto")

    def test_recargar_desactiva_mini_mixto_antigua(self):
        # Simula una base de datos que todavia tiene la categoria antigua
        mini = Categoria.objects.create(
            nombre="Mini Mixto", rama=Categoria.Rama.MIXTO, orden=99,
        )
        ReglaCategoria.objects.create(
            categoria=mini, edad_min=6, edad_max=9, temporada=TEMPORADA,
        )

        call_command("cargar_categorias", temporada=TEMPORADA, verbosity=0)

        mini.refresh_from_db()
        self.assertFalse(mini.activa)
        # Sin superposicion: sigue funcionando el calculo
        self.assertEqual(self.categoria_de(date(2018, 5, 1), Categoria.Rama.DAMAS).nombre, "U9 Mixto")
    # <<< FIN NUEVO (HU-05) --------------------------------------------

    # FIN NUEVO AGREGADO


class PaginasTest(TestCase):
    def test_portada_responde(self):
        respuesta = self.client.get(reverse("inicio"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Ayllu Basket")

    def test_login_responde(self):
        respuesta = self.client.get(reverse("login"))
        self.assertEqual(respuesta.status_code, 200)

    def test_panel_exige_sesion_iniciada(self):
        respuesta = self.client.get(reverse("panel"))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse("login"), respuesta.url)


# >>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>
# NUEVO (HU-05) - Miguel: pruebas de la excepcion manual
# >>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

from .models import Apoderado, HistorialCategoria, Jugador
from .services import (asignar_categoria_automatica, cambiar_categoria_manual, destinos_excepcion_categoria,
                       reglas_excepcion_categoria, tiene_excepcion_manual)


class ExcepcionCategoriaTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()

        grupo, _ = Group.objects.get_or_create(name="Administración")
        cls.secretaria = Usuario.objects.create_user(
            rut="22222222-2", password="clave-segura-123",
        )
        cls.secretaria.groups.add(grupo)

        cls.apoderado = Usuario.objects.create_user(
            rut="11111111-1", password="clave-segura-123",
        )
        Apoderado.objects.create(
            usuario=cls.apoderado, rut="11111111-1",
            nombres="Carolina", apellidos="Vergara", telefono="1",
        )

    def setUp(self):
        self.jugador = Jugador.objects.create(
            rut="23456789-6", nombres="Miguel", apellidos="Cortes",
            fecha_nacimiento=date(2012, 3, 15),
            rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
        )
        asignar_categoria_automatica(self.jugador)
        self.u17 = Categoria.objects.get(nombre="U17 Varones")
        self.url = reverse("categorias_jugadores")
        self.ascenso = reverse("cambio_categoria_jugador", args=[self.jugador.pk, "ascender"])

    def enviar_ascenso(self, destino, motivo):
        return self.client.post(self.ascenso, {
            "revision": self.jugador.historial_categorias.latest("pk").pk,
            "categoria_id": destino.pk, "motivo": motivo,
        })

    def test_puede_volver_a_su_categoria_por_edad(self):
        u15 = self.jugador.categoria_actual
        cambiar_categoria_manual(self.jugador, self.u17, self.secretaria, "Sube por rendimiento")
        self.assertIn(u15, destinos_excepcion_categoria(self.jugador, reglas_excepcion_categoria()))
        cambiar_categoria_manual(self.jugador, u15, self.secretaria, "Vuelve a su categoría")
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.categoria_actual, u15)
        self.assertFalse(tiene_excepcion_manual(self.jugador))
        self.assertNotIn(u15, destinos_excepcion_categoria(self.jugador, reglas_excepcion_categoria()))

    def test_administracion_ve_la_pantalla(self):
        self.client.force_login(self.secretaria)
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Miguel")

    def test_filtros_por_categoria_rama_y_tipo(self):
        from django.utils import timezone
        otra = Jugador.objects.create(
            rut="12345678-5", nombres="Sofía", apellidos="Rivas",
            fecha_nacimiento=date(timezone.localdate().year - 7, 1, 1),
            rama=Jugador.Rama.DAMAS, estado=Jugador.Estado.ACTIVO,
        )
        asignar_categoria_automatica(otra)
        u15 = self.jugador.categoria_actual
        self.client.force_login(self.secretaria)
        fila_miguel = reverse("detalle_categoria_jugador", args=[self.jugador.pk]) + "?"
        fila_sofia = reverse("detalle_categoria_jugador", args=[otra.pk]) + "?"
        respuesta = self.client.get(self.url, {"categoria": u15.pk})
        self.assertContains(respuesta, fila_miguel)
        self.assertNotContains(respuesta, fila_sofia)
        respuesta = self.client.get(self.url, {"rama": "DAMAS"})
        self.assertContains(respuesta, fila_sofia)
        self.assertNotContains(respuesta, fila_miguel)
        cambiar_categoria_manual(self.jugador, self.u17, self.secretaria, "Sube por rendimiento")
        respuesta = self.client.get(self.url, {"tipo": "excepcion"})
        self.assertContains(respuesta, fila_miguel)
        self.assertNotContains(respuesta, fila_sofia)
        respuesta = self.client.get(self.url, {"tipo": "edad"})
        self.assertContains(respuesta, fila_sofia)
        self.assertNotContains(respuesta, fila_miguel)
        # Valores inventados se ignoran sin error
        for params in ({"categoria": "abc"}, {"categoria": "999999"}, {"rama": "OTRA"}, {"tipo": "x' OR 1=1"}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get(self.url, params).status_code, 200)

    def test_apoderado_no_puede_entrar(self):
        self.client.force_login(self.apoderado)
        respuesta = self.client.get(self.url)
        self.assertRedirects(respuesta, reverse("panel"), fetch_redirect_response=False)

    def test_rechaza_descenso_y_cruce_de_rama_incluso_por_post(self):
        self.client.force_login(self.secretaria)
        historial = self.jugador.historial_categorias.count()
        for nombre in ("U7 Mixto", "U17 Damas", "U15 Varones"):
            with self.subTest(nombre=nombre):
                destino = Categoria.objects.get(nombre=nombre)
                respuesta = self.enviar_ascenso(destino, "Prueba de destino")
                self.assertContains(respuesta, "El destino seleccionado no está disponible")
                self.jugador.refresh_from_db()
                self.assertEqual(self.jugador.categoria_actual.nombre, "U15 Varones")
                self.assertEqual(self.jugador.historial_categorias.count(), historial)
                self.assertNotContains(respuesta, f'<option value="{destino.pk}">')

    def test_mixta_solo_asciende_un_tramo_desde_la_natural(self):
        from django.utils import timezone
        self.jugador.fecha_nacimiento = date(timezone.localdate().year - 7, 1, 1)
        self.jugador.rama = Jugador.Rama.DAMAS
        self.jugador.save()
        asignar_categoria_automatica(self.jugador)
        u7 = self.jugador.categoria_actual
        u9 = Categoria.objects.get(nombre="U9 Mixto")
        self.client.force_login(self.secretaria)
        respuesta = self.client.get(self.ascenso)
        self.assertContains(respuesta, "U9 Mixto")
        self.assertNotContains(respuesta, "<select")
        self.assertEqual(self.enviar_ascenso(u9, "Ascenso autorizado").status_code, 302)
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.categoria_actual, u9)
        self.assertEqual(destinos_excepcion_categoria(self.jugador, reglas_excepcion_categoria()), [u7])

    def test_excepcion_exige_motivo(self):
        self.client.force_login(self.secretaria)
        self.assertContains(self.enviar_ascenso(self.u17, "   "), "Escribe el motivo")
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.categoria_actual.nombre, "U15 Varones")

    def test_excepcion_con_motivo_cambia_y_deja_historial(self):
        self.client.force_login(self.secretaria)
        self.enviar_ascenso(self.u17, "Autorizado por el entrenador")
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.categoria_actual, self.u17)

        ultimo = self.jugador.historial_categorias.order_by("-fecha", "-pk").first()
        self.assertEqual(ultimo.tipo_cambio, HistorialCategoria.TipoCambio.EXCEPCION_MANUAL)
        self.assertEqual(ultimo.cambiado_por, self.secretaria)

    def test_recalcular_no_pisa_la_excepcion_manual(self):
        self.client.force_login(self.secretaria)
        self.enviar_ascenso(self.u17, "Autorizado por el entrenador")
        self.jugador.refresh_from_db()

        asignar_categoria_automatica(self.jugador)

        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.categoria_actual, self.u17)
# FIN NUEVO (HU-05)

# HU-15: los avisos sin leer también se presentan en el panel principal.
from finanzas.models import AvisoCobranza
from .models import ApoderadoJugador


class AvisosPanelPrincipalTests(TestCase):
    def setUp(self):
        Usuario = get_user_model()
        self.tesoreria = Usuario.objects.create_user(
            rut="12345678-5",
            first_name="Tesorería",
        )
        self.jugador_usuario = Usuario.objects.create_user(
            rut="11111111-1",
            first_name="Camila",
            last_name="Adulta",
        )
        self.jugador = Jugador.objects.create(
            usuario=self.jugador_usuario,
            rut=self.jugador_usuario.rut,
            nombres="Camila",
            apellidos="Adulta",
            fecha_nacimiento=date(2000, 5, 10),
            rama=Jugador.Rama.DAMAS,
            estado=Jugador.Estado.ACTIVO,
            procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )
        self.client.force_login(self.jugador_usuario)

    def crear_aviso(self, destinatario, detalle="Revisar mensualidad pendiente."):
        return AvisoCobranza.objects.create(
            jugador=self.jugador,
            responsable=self.tesoreria,
            fecha_aviso=date(2026, 11, 29),
            medio="WhatsApp",
            destinatario=destinatario.get_full_name(),
            usuario_destinatario=destinatario,
            detalle=detalle,
        )

    def test_jugador_adulto_ve_sus_avisos_sin_leer_en_el_panel(self):
        self.crear_aviso(self.jugador_usuario)

        respuesta = self.client.get(reverse("panel"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Avisos de Tesorería")
        self.assertContains(respuesta, "Camila Adulta")
        self.assertContains(respuesta, "Revisar mensualidad pendiente.")
        self.assertContains(respuesta, "Revisar avisos")

    def test_apoderado_ve_solo_los_avisos_dirigidos_a_su_cuenta(self):
        Usuario = get_user_model()
        usuario_apoderado = Usuario.objects.create_user(
            rut="22222222-2",
            first_name="Ana",
            last_name="Apoderada",
        )
        apoderado = Apoderado.objects.create(
            usuario=usuario_apoderado,
            rut=usuario_apoderado.rut,
            nombres="Ana",
            apellidos="Apoderada",
            telefono="+56911111111",
        )
        jugador_menor = Jugador.objects.create(
            rut="33333333-3",
            nombres="Tomás",
            apellidos="Menor",
            fecha_nacimiento=date(2012, 5, 10),
            rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
            procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )
        ApoderadoJugador.objects.create(
            apoderado=apoderado,
            jugador=jugador_menor,
            parentesco="Madre",
            activo=True,
            puede_gestionar=True,
            es_principal=True,
        )
        AvisoCobranza.objects.create(
            jugador=jugador_menor,
            responsable=self.tesoreria,
            fecha_aviso=date(2026, 11, 29),
            medio="Llamada telefónica",
            destinatario="Ana Apoderada",
            usuario_destinatario=usuario_apoderado,
            detalle="Aviso dirigido a la apoderada.",
        )

        self.client.force_login(usuario_apoderado)
        respuesta = self.client.get(reverse("panel"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Avisos de Tesorería")
        self.assertContains(respuesta, "Tomás Menor")
        self.assertContains(respuesta, "Aviso dirigido a la apoderada.")

    def test_no_muestra_avisos_dirigidos_a_otra_cuenta(self):
        otro_usuario = get_user_model().objects.create_user(
            rut="44444444-4",
            first_name="Otra",
            last_name="Cuenta",
        )
        self.crear_aviso(otro_usuario, detalle="Este aviso no es para Camila.")

        respuesta = self.client.get(reverse("panel"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, "Avisos de Tesorería")
        self.assertNotContains(respuesta, "Este aviso no es para Camila.")

    def test_panel_muestra_como_maximo_dos_avisos_y_conserva_el_total(self):
        self.crear_aviso(self.jugador_usuario, detalle="Aviso uno.")
        self.crear_aviso(self.jugador_usuario, detalle="Aviso dos.")
        self.crear_aviso(self.jugador_usuario, detalle="Aviso tres.")

        respuesta = self.client.get(reverse("panel"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context["avisos_panel_no_leidos"], 3)
        self.assertEqual(len(respuesta.context["avisos_panel"]), 2)

