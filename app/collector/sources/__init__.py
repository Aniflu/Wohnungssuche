from collector.sources import (adler, deutschewohnen, gewobag, howoge,
                               inberlinwohnen, kleinanzeigen, vonovia)

SOURCES = {
    kleinanzeigen.NAME: kleinanzeigen,
    gewobag.NAME: gewobag,
    howoge.NAME: howoge,
    inberlinwohnen.NAME: inberlinwohnen,
    vonovia.NAME: vonovia,
    deutschewohnen.NAME: deutschewohnen,
    adler.NAME: adler,
}
