# Despliegue de Ledesma Participa (estado al 14/12/2026)

Nota para quien continúe el trabajo (persona o Claude Duet).

## Cómo se despliega
- Rama de producción: `fix-geo-urgente-copy`. **Cada push se despliega solo** (variable `DESPLIEGUE_AUTOMATICO=si`).
- Workflow «Desplegar al VPS»: a mano se puede `verificar`, `desplegar`, `revertir` o ver `estado`.
- Antes de reiniciar se respalda lo que se pisa; si falla la copia, el arranque o la salud, vuelve atrás solo.
- Para frenar el automático: `gh variable set DESPLIEGUE_AUTOMATICO --body no`.

## Reglas
- El código se cambia en GitHub, no en el servidor: el despliegue pisa lo editado a mano.
- `config/riesgo_editorial.json`, `config/scoring_editorial.json` y `config/series_editoriales.json`
  tienen versión propia en el servidor. El despliegue no las toca y **no se publican**. Los cambios se aplican allá.
- Un cambio en `requirements.txt` frena el despliegue: las dependencias se instalan a mano.
- En el servidor no correr `git` como root dentro de la carpeta de la aplicación: puede dejar `.git/index`
  sin permisos y cortar la publicación del sitio.
- La rama `main` es la que publica el sitio (commits automáticos); no es la rama del código.

## Hecho el 14/12/2026
- Se conciliaron en la rama el código que solo estaba en el servidor y el PR #1.
- Probados desde GitHub Actions: despliegue, reversión (archivos idénticos a los previos) y nuevo despliegue.
- Pruebas: la rama ya fallaba 63 (no agregadas por este trabajo); con las reglas privadas fallan además
  algunas escritas para las reglas anteriores. Queda pendiente actualizarlas.
