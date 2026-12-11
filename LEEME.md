# VaultOp: prueba en red pública (testnet4 y mainnet)

Este kit crea una bóveda VaultOp pequeña, del tamaño de tu depósito, con la opción C completa (escalera, feeder y pocket) en una red pública, a través de mempool.space. Hace todo el flujo del paper:

1. Depósito (en mainnet, con 6 confirmaciones) y split firmado y guardado, todavía sin publicar.
2. Carteras de envío y recepción sin cruces, verificadas.
3. Firma de cada candado PQSB una sola vez, validación con la librería de consenso de Bitcoin Core y **destrucción de las llaves antes de publicar nada**.
4. Retiros de lo que quieras, cuando quieras (`withdraw MONTO`), usando la escalera, el feeder y el pocket, directo a tu dirección. `close` devuelve el resto.

Al final deja un recibo con todas las transacciones y sus enlaces.

**No hace falta servidor, nodo de Bitcoin ni GPU.** Firma a nivel 80.09 bits, que la spec permite para candados de menos de 0.5 BTC. En una laptop normal cada firma tarda de 1 a 4 minutos; en una Mac con chip M usa la GPU y tarda segundos.

> Código sin auditoría. En mainnet usa solo un monto que estés dispuesto a perder. Por eso el script **no deja correr mainnet sin antes haber terminado el ensayo en testnet4**.

## 1. Instalación (una sola vez, ~10 minutos)

Necesitas git, Python 3, un compilador de C++ y Rust:
- **Mac:** `xcode-select --install`, y luego Rust desde https://rustup.rs
- **Linux:** `sudo apt install git python3 build-essential`, y luego Rust desde https://rustup.rs
- **Windows:** instala WSL con Ubuntu y sigue los pasos de Linux dentro de Ubuntu.

Después, en esta carpeta:

```bash
bash setup.sh
```

## 2. Ensayo en testnet4 (gratis, ~4 horas, la computadora encendida)

```bash
python3 vault_public.py --dir trial-testnet4 plan --network testnet4 --return auto
```

Te muestra una dirección `tb1…` y el monto (unos 108,000 sats de testnet4). Consigue esas monedas en https://mempool.space/testnet4/faucet (entras con tu GitHub) y mándalas a esa dirección. Puede ser más del monto pedido: el sobrante regresa. Luego:

```bash
python3 vault_public.py --dir trial-testnet4 run
```

El script espera el depósito y hace todo solo. Tarda varias horas porque cada paso espera bloques: 6 confirmaciones del split, un bloque por cada paso de cadena y los retrasos de los scripts de destino. **Si se corta, vuelve a correr el mismo comando** y sigue donde iba. Para ver cómo va desde otra terminal:

```bash
python3 vault_public.py --dir trial-testnet4 status
```

Al terminar queda `testnet4-receipt.json` en esta carpeta. Sin ese archivo, mainnet no arranca.

## 3. Prueba en mainnet

Necesitas una dirección `bc1…` tuya para recibir lo que regresa.

```bash
python3 vault_public.py --dir trial-mainnet plan --network mainnet --return bc1TU_DIRECCION --i-accept-the-risk --skip-rehearsal
```

(`--skip-rehearsal` solo si no tienes `testnet4-receipt.json`.) Manda **al menos** el monto que te indica, desde una billetera SegWit (dirección `bc1q…`), (lo que sobre regresa) (unos 108,000 sats a 3 sat/vB; depende de las comisiones del momento) y corre:

```bash
python3 vault_public.py --dir trial-mainnet run
```

**Costo:** a 3 sat/vB se gastan unos 39,000 sats en comisiones (~US$18); el resto, ~69,000 sats, vuelve a tu dirección. Si las comisiones están altas, espera un día tranquilo: el costo es proporcional a la tasa. Puedes fijarla con `--feerate N` en `plan`.

## Qué guardar y qué no

- `trial-*/release-library-copy1..3.json`: las transacciones firmadas. **Después de destruir las llaves, son el único camino para mover esos fondos.** Copia cada una a un lugar distinto (USB, nube, otra computadora).
- `trial-*/state.pkl`: contiene llaves vivas (depósito, pocket y destinos) hasta el final. Es privado: no lo compartas ni lo subas a ningún lado.
- `trial-*/trial.log`: el registro completo, y `*-receipt.json`, el recibo con todos los txid para el paper.

## Si algo se detiene

- **Vuelve a correr `run`:** retoma donde iba y vuelve a publicar los mismos bytes si una transacción se perdió (por ejemplo, tras un reorg).
- **`sweep`** devuelve a tu dirección lo que quede en el pocket.
- Si aparece un error, copia las últimas líneas de `trial.log` y pásamelas.

## Cambios del kit v3 (10 dic 2026)

- Orden nuevo: el split se firma y se guarda sin publicar; se firman y validan todos los pasos; se borran las llaves de las cadenas; recién entonces se publica el split. La llave del depósito se borra cuando el split confirma. En mainnet el depósito debe tener 6 confirmaciones antes de firmar.
- Antes de publicar cualquier paso o pago del bolsillo, el kit comprueba que cada salida la puede gastar algo que la bóveda tiene (paso guardado y válido, o llave guardada con comisión cubierta). Si no, no publica nada.
- Reanudar después de una caída nunca repite un paso, nunca paga dos veces y nunca firma un candado con bytes distintos.
- Reenvía los mismos bytes cuando una reorganización quita una confirmación.
- `run --skip-unpayable`: marca como saltado un retiro que la bóveda ya no puede pagar y sigue con los destinos.
- Pruebas: `tests/harness.py` provoca una caída en cada punto de guardado; resultados v3 (138 casos) y v4 en paralelo (136 casos) en `tests/crash_results/`.

## Cambio del kit v4 (10 dic 2026, tarde)

- Por defecto, cada paso de la escalera paga directo a la dirección del dueño. La bóveda protege los fondos mientras están dentro, incluido el bolsillo; su garantía termina cuando un retiro llega a la dirección del usuario.
- `plan --protected-destinations` activa el complemento opcional: cada paso paga a un script con recuperación inmediata, dueño después de una espera y herederos después de otra.
- El retraso BIP 68 del feeder se mantiene: limita qué tan rápido puede llenarse un bolsillo comprometido.

## v5: configurable (10 dic 2026, noche)

- Depositas lo que quieras (desde unos 85,000 sats; a nivel 80 hasta unos 1.25 BTC de bóveda, porque cada candado tiene tope de 0.5 BTC; más grande con `--level 88`). La bóveda se arma con lo que llega: 50 unidades, la misma escalera 10/5 + feeder del trial en mainnet.
- Después de sellarla: `withdraw MONTO` saca lo que quieras cuando quieras, redondeado al paso de la bóveda (1/50). Si no se puede exacto, la escalera paga un poco más y el extra se acredita al siguiente retiro. Todo llega a tu dirección: nada se queda atrapado.
- `close` libera todo lo que queda a tu dirección y escribe el recibo.
- Quitados: los destinos protegidos (recovery/owner/herederos). Los pagos van directo. El BIP 68 queda solo en el paso 2 del feeder (2 bloques): es el freno si alguien roba la llave del bolsillo y la librería.
- Pruebas: caída en cada guardado, de depósito a close, resultados en `tests/crash_results/`.
