# Imágenes de la web (fase 10)

Todas las fotos son de **Unsplash**, se descargaron en local a partir de
`images.unsplash.com` y se convirtieron a WebP optimizado (calidad 82) dentro de
`app/static/images/`. La web no enlaza imágenes externas en caliente.

Unsplash permite usar sus fotos gratis, también con fines comerciales, bajo la
[Unsplash License](https://unsplash.com/license). Se recomienda mantener este
registro de créditos si se publica la demo.

| Archivo local | Uso | Fuente original (Unsplash) |
|---|---|---|
| `hero-atelier.webp` | Hero de la portada | [photo-1605497788044-5a32c7078486](https://images.unsplash.com/photo-1605497788044-5a32c7078486) |
| `afeitado-atelier.webp` | Bloque «Tu próxima cita» | [photo-1503951914875-452162b0f3f1](https://images.unsplash.com/photo-1503951914875-452162b0f3f1) |
| `interior-atelier.webp` | Apoyo visual del local (reserva) | [photo-1585747860715-2ba37e788b70](https://images.unsplash.com/photo-1585747860715-2ba37e788b70) |
| `barbero-mateo.webp` | Retrato de Mateo Ruiz | [photo-1500648767791-00dcc994a43e](https://images.unsplash.com/photo-1500648767791-00dcc994a43e) |
| `barbero-ivan.webp` | Retrato de Iván Gómez | [photo-1507003211169-0a1dd7228f2d](https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d) |
| `barbero-ruben.webp` | Retrato de Rubén Soto | [photo-1506794778202-cad84cf45f1d](https://images.unsplash.com/photo-1506794778202-cad84cf45f1d) |

## Notas

- Los barberos son personajes ficticios de la demo; los retratos se usan solo
  como ilustración y no representan a personas reales del proyecto.
- Los nuevos barberos creados desde el panel no tienen foto: la web muestra
  sus iniciales.
- **Pexels** y **Pixabay** son alternativas gratuitas válidas. En esta fase se
  intentó Pexels primero, pero su web bloqueó la descarga automatizada, así que
  se usaron fotos de Unsplash.
- Si se sustituye una imagen, mantén el nombre del archivo o actualiza la ruta
  en `app/core/templating.py` y en las plantillas que correspondan.
