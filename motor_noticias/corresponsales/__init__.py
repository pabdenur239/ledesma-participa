"""Corresponsales de Ledesma Participa por WhatsApp (31/12/2026).

Recibe por la API oficial de WhatsApp (Cloud API de Meta) lo que mandan los
corresponsales registrados al número del medio, lo pasa por el MISMO
circuito editorial que la carga manual del panel (`ingreso_manual`) y deja
que la dirección autorice, corrija o cancele desde su WhatsApp personal.

Costo cero por diseño: solo se envían mensajes de servicio (respuestas
dentro de la ventana de 24 h que abre la otra persona al escribir), nunca
plantillas pagas. Lo que no se puede mandar porque la ventana está cerrada
queda en cola hasta que esa persona vuelva a escribir.

Nada de esto corre si el servicio `ledesma-corresponsales` no está
instalado y configurado (ver deploy/corresponsales/INSTALAR.md)."""
