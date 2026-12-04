# MoccaCream para Android

El APK ejecuta la caja local en la tablet. Empaqueta Django y los recursos web con Chaquopy. Abre la interfaz en un WebView y mantiene SQLite en el almacenamiento privado de la aplicación. El servidor escucha en `127.0.0.1:8765`.

En el primer arranque, configura la clave del usuario `admin` y abre un turno desde **Finanzas**. La base nueva contiene el menú de MoccaCream y comienza con el inventario vacío. Al actualizar desde la versión anterior, la app crea una copia de la base anterior. Puedes exportarla desde **Ajustes → Guardar respaldo anterior**. Instala el APK como actualización para conservar el acceso al archivo anterior.

## Compilar

Desde la raíz del repositorio, con JDK 17 o 21, Gradle 8.11.1, Android SDK 35 y Python 3.12 instalados:

```powershell
gradle -p android :app:assembleDebug
```

La compilación usa el Python de `.venv` en Windows cuando existe. Puedes indicar otro intérprete con `-PmoccaBuildPython=RUTA`. El APK para la tablet queda en `android/app/build/outputs/apk/debug/app-debug.apk`. Para compilar para un emulador x86 de 64 bits, agrega `-PmoccaAbi=x86_64`.
