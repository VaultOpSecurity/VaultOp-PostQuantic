# Bóveda Bitcoin post-cuántica sin llaves: kit de prueba

Versión en español del README. Si algo difiere, manda el README en inglés.

Este kit crea y opera una bóveda en Bitcoin cuyas llaves se destruyen antes de que entren los fondos. Cada liberación se firma con las firmas de un solo uso PQSB de Espresso Systems (SegWit P2WSH). Funciona hoy, sin soft fork. Es experimental y sin auditar: úsalo solo con montos pequeños.

## Cómo funciona

1. **`plan`**: te da una dirección de depósito.
2. **Depósito**: mandas un solo depósito del monto que quieras (desde unos 85,000 sats a 3 sat/vB hasta unos 1.25 BTC de bóveda, porque a nivel 80 cada candado tiene tope de 0.5 BTC). En mainnet el kit espera 6 confirmaciones.
3. **Armar y sellar** (`run`): la bóveda se arma con lo que llegó, en 50 unidades: una escalera de dos cadenas (10 y 5 unidades, dos pasos cada una) y un feeder de dos pasos de 10 unidades que rellena un bolsillo vivo para pagos exactos. El kit firma el split y lo guarda sin publicarlo, firma y valida cada paso con la librería de consenso de Bitcoin Core, guarda la librería en 3 copias y destruye las llaves. Solo entonces publica el split.
4. **`withdraw MONTO`**: retira lo que quieras, cuando quieras, redondeado al paso de la bóveda (1/50). Si un monto no sale exacto, la escalera paga un poco más y el extra se acredita al siguiente retiro. Todo llega a tu dirección: nada se queda atrapado.
5. **`close`**: libera todo lo que queda a tu dirección y escribe el recibo.

## Instalación (una vez, ~10 minutos)

Necesitas Linux o macOS (en Windows, WSL con Ubuntu), Python 3.10 o más nuevo, git, un compilador de C y Rust (rustup.rs). No hace falta nodo de Bitcoin ni GPU: el kit usa mempool.space y a nivel 80 basta una laptop.

```
bash setup.sh
```

## Probarlo

**1. En tu computadora, sin dinero** (necesitas los binarios de Bitcoin Core):

```
BITCOIN_BIN=/ruta/a/bitcoin/bin python3 vault_public.py --dir selftest selftest
```

**2. En testnet4**, con monedas de un faucet de testnet4:

```
python3 vault_public.py --dir trial-testnet4 plan --network testnet4 --return auto
python3 vault_public.py --dir trial-testnet4 run
python3 vault_public.py --dir trial-testnet4 withdraw 20000
python3 vault_public.py --dir trial-testnet4 close
```

**3. En mainnet, con un monto pequeño.** Primero termina el ensayo en testnet4: `plan` busca su `testnet4-receipt.json`.

```
python3 vault_public.py --dir trial-mainnet plan --network mainnet --return <tu dirección> --i-accept-the-risk
python3 vault_public.py --dir trial-mainnet run
python3 vault_public.py --dir trial-mainnet withdraw <sats>
python3 vault_public.py --dir trial-mainnet status
python3 vault_public.py --dir trial-mainnet close
```

En mainnet solo se acepta nivel 80.

## Si algo se detiene

- **Vuelve a correr `run`**: retoma donde iba, con los mismos bytes guardados.
- **`refund`**: si el sellado falla o te arrepientes antes de publicar el split, devuelve el depósito.
- **`sweep`**: devuelve a tu dirección lo que quede bajo una llave viva.

## Qué guardar

- `trial-*/release-library-copy1..3.json`: las transacciones firmadas. Después de destruir las llaves, son el único camino para mover los fondos. Guarda cada copia en un lugar distinto.
- `trial-*/state.pkl`: tiene llaves vivas (depósito y bolsillo) hasta el cierre. Es privado. La destrucción de llaves en este kit es lógica: se borran del archivo, pero en un disco (sobre todo SSD) pueden quedar copias viejas.

## Costo

Cada liberación o pago del bolsillo cuesta unos 3,570 sats a 3 sat/vB. Armar y sellar una bóveda cuesta unos 55,000 sats en comisiones y presupuesto del bolsillo, sin importar su tamaño; parte del presupuesto vuelve al cerrar. En una bóveda pequeña eso es una parte grande.

## Licencia

No se otorga licencia. El código y los resultados se publican para revisión. Para cualquier otro uso: inquiries@vaultop.com.
