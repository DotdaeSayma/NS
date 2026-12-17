# Glosario de la traducción

Español neutro de México, con tuteo ("Recarga el juego", "Tienes 3 intentos"). Este archivo manda: si una
traducción del catálogo no coincide con él, se corrige la traducción.

## Reglas de forma (las valida `tools-traducir.py`)

- Se conservan idénticos, en la misma cantidad: marcadores entre corchetes (`[valAMOUNT_1]`, `[Item]`,
  `[Facebook Name]`, también `[Delete]`), `%s`, `%d`, `{0}`, etiquetas HTML con sus atributos
  (`<font color='#ff0000'>`, `<br>`, `<a href="event:...">`), entidades (`&nbsp;`), saltos `\n` y `\r`.
- Se conservan los espacios al principio y al final: muchas cadenas son trozos que el juego concatena
  (`"Damage: "` → `"Daño: "`, `" wins!"` → `" gana!"`).
- Signos de apertura `¿` y `¡` cuando la frase completa está en la cadena. Si la cadena es un trozo que
  empieza a media frase, no se fuerza.
- Números, porcentajes y símbolos (`+`, `x2`, `%`) igual que en el original.
- Mayúsculas: igual que el original en títulos y botones (`Mission Room` → `Sala de Misiones`,
  `OK` → `OK`, `CLAIM` → `RECLAMAR`).
- Largo: botones y etiquetas cortas deben quedar cortos (máximo ~30 % más largos que el inglés).

## Se quedan igual

- Nombres propios: personajes (Shin, Kojima, Kyotaro, Yamata no Orochi), mascotas, aldeas con nombre
  propio, eventos con nombre propio, el juego (Ninja Saga).
- Términos japoneses: jutsu, Ninjutsu, Taijutsu, Genjutsu, Kinjutsu, Senjutsu, Kekkei Genkai, Genin,
  Chunin, Jounin, Special Jounin, Kage, Hokage, Sennin, Shinobi, Kunai, Shuriken, Katana, chakra (en
  minúscula como sustantivo común), Bijuu.
- Abreviaturas de estadísticas: **HP**, **CP**, **XP**, **SP**, **TP** (el HUD las trae dibujadas en
  inglés). "Max HP" → "HP máximo".
- Monedas: Gold → **Oro**; Token(s) → **Token(s)**; Saga Tokens → **Tokens Saga**; Ninja Emblem → **Emblema
  Ninja**; Emblem User → **Usuario con Emblema**; Free User → **Usuario gratis**.

## Interfaz y lugares

| Inglés | Español |
|---|---|
| Academy | Academia |
| Arena | Arena |
| Battle | Combate |
| Clan | Clan |
| Cooperative Hunting | Cacería cooperativa |
| Headquarters | Cuartel general |
| Hunting House | Casa de Cacería |
| Mission Room | Sala de Misiones |
| Pet Centre / Pet Center | Centro de Mascotas |
| Recruit Friends | Reclutar amigos |
| Shop | Tienda |
| Talent | Talento |
| Training Hall | Salón de entrenamiento |
| Hot Spring | Aguas termales |
| Ramen (shop) | Ramen |
| Temple | Templo |
| Profile | Perfil |
| Pets | Mascotas |
| Gear | Equipo |
| Option(s) | Opciones |
| Inventory | Inventario |
| Select Character | Elige personaje |
| Create / Delete / Play | Crear / Borrar / Jugar |
| Claim | Reclamar |
| Reward(s) | Recompensa(s) |
| Buy / Sell / Use / Equip | Comprar / Vender / Usar / Equipar |
| Confirm / Cancel / Close / Back / Next | Confirmar / Cancelar / Cerrar / Atrás / Siguiente |
| Yes / No / OK | Sí / No / OK |
| Level / Lv. | Nivel / Nv. |
| Rank | Rango |
| Male / Female | Hombre / Mujer |
| Package | Paquete |
| New! | ¡Nuevo! |
| Coming Soon | Próximamente |
| Event | Evento |
| Daily Login | Inicio de sesión diario |
| Friend(s) | Amigo(s) |
| Invite | Invitar |
| Leaderboard | Clasificación |
| Season | Temporada |

## Combate

| Inglés | Español |
|---|---|
| Attack | Atacar (botón) / Ataque (sustantivo) |
| Charge | Cargar (recupera CP) |
| Run / Flee | Huir |
| Damage | Daño |
| Critical | Crítico |
| Dodge | Esquivar (verbo) / Evasión (estadística) |
| Accuracy | Precisión |
| Agility | Agilidad |
| Cooldown | Enfriamiento |
| Turn(s) | Turno(s) |
| Round | Ronda |
| Buff / Debuff | Mejora / Perjuicio |
| Burn / Burning | Quemadura / Quemado |
| Stun | Aturdimiento (estado) / aturdir (verbo) |
| Poison | Veneno / envenenar |
| Bleeding | Sangrado |
| Chaos | Caos |
| Fear | Miedo |
| Sleep | Sueño / dormir |
| Freeze / Frozen | Congelar / Congelado |
| Blind | Ceguera |
| Weaken | Debilitar |
| Slow | Lentitud / ralentizar |
| Restrict / Restriction | Restricción |
| Bundle | Atadura |
| Petrify / Petrification | Petrificación |
| Purify | Purificar |
| Drain | Drenar |
| Reflect | Reflejar |
| Heal / Recover / Restore | Curar / Recuperar / Restaurar |
| Shield / Barrier | Escudo / Barrera |
| Internal Injury | Herida interna |
| Hallucination | Alucinación |
| Target | Objetivo |
| User / Caster | Usuario |
| Enemy / Enemies | Enemigo / Enemigos |
| Victory / Defeat | Victoria / Derrota |
| Win / Lose | Ganar / Perder |

## Elementos y equipo

| Inglés | Español |
|---|---|
| Fire / Wind / Lightning / Earth / Water | Fuego / Viento / Rayo / Tierra / Agua |
| Fire Release (y demás "Release") | Elemento Fuego |
| Weapon | Arma |
| Back Item | Objeto de espalda |
| Accessory | Accesorio |
| Clothing / Set | Ropa / Conjunto |
| Hair | Peinado |
| Consumable Item | Consumible |
| Material | Material |
| Essence | Esencia |
| Scroll | Pergamino |
| Bloodline | Línea de sangre |
| Talent | Talento |
| Mission | Misión |
| Grade A / B / C / S | Grado A / B / C / S |
