# Importador de menús Escolapias

Desde la raíz del proyecto, con Python 3.10+:

```sh
python3 -m pip install PyMuPDF Pillow
python3 scripts/importar_menus.py --mes 2026-12 --listar
python3 scripts/importar_menus.py --mes 2026-12 --modo texto \
  --salida /tmp/escolapias-2026-12.json \
  --informe /tmp/escolapias-2026-12-informe.json \
  --comparar data/2026/diciembre.json
python3 -m unittest discover -s scripts -p 'test_importar_menus.py'
```

- Sin `--mes`, usa el mes actual en España. Para enero: `--mes 2027-01`.
- El script lee los enlaces de la web oficial y descarga hasta cuatro PDFs a la vez. Solo acepta PDFs del dominio oficial y comprueba el mes, el título y la rejilla.
- Por defecto usa texto y coordenadas; si no reconoce la rejilla, intenta PNG a 300 ppp y Tesseract con el idioma `spa`. Instala Tesseract y su paquete de español para la ruta OCR. Usa `--modo texto` si no quieres ese respaldo.
- El JSON de salida reproduce el formato que consume la SPA y es un **candidato**, no una publicación. El informe conserva los enlaces y hashes SHA-256, y separa incidencias de calendario, variantes, contenido y separación de platos.
- El importador no escribe en `data/` por defecto, no sobrescribe archivos y no guarda candidato si falla alguna descarga o documento. Si la web aún no lista un mes, devuelve código 3; para fallo de conversión devuelve 2.
- Para un proceso programado, comparar los hashes o el JSON normalizado antes de notificar, conservar un candidato fechado e inspeccionar cualquier duda o variante de alergias antes de actualizar la SPA. No tratar el candidato como información médica ni como sustituto del PDF oficial.

## Repetir la regresión de noviembre

El colegio retiró estos enlaces de la página principal, pero sus PDFs históricos siguen en el dominio oficial. El manifiesto guarda las siete URL verificadas. No se usa para consultar meses nuevos.

```sh
uv run --with pymupdf --with pillow python scripts/importar_menus.py \
  --mes 2026-11 --modo texto \
  --manifiesto scripts/noviembre-2026-urls.json \
  --comparar data/2026/noviembre.json \
  --salida /tmp/escolapias-2026-11.json \
  --informe /tmp/escolapias-2026-11-informe.json
```

Diciembre se puede repetir sin manifiesto mientras el colegio lo mantenga en la portada. Las rutas de salida deben estar libres. Solo tras revisar el candidato mensual completo, intégralo en el flujo normal: guarda el array en `parsed/AAAA/MM/menu-AAAA-MM.json` y ejecuta `node scripts/generate-menus.mjs` para regenerar el índice y los datos. El script de importación no ejecuta ese paso ni hace commit o push.
