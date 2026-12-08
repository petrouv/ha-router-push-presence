# RouterOS text encoding: how lease comments reach the integration

Checked on 2026-11-13 on a router with the `wifi` package. The version was not recorded; the commands below use
`json.no-string-conversion`, which needs RouterOS 7.17 or newer.

## Question

RouterOS stores strings as raw bytes and does not track their encoding. The publisher
sends DHCP lease comments (the `label` of a host record) with
`:serialize to=json options=json.no-string-conversion`.
Can non-UTF-8 text, such as Windows-1251 from old WinBox versions, reach Home Assistant,
and in what form?

## Checks and results

1. How `:serialize` handles bytes above 0x7F. Each string is built from hex escapes, so the
   terminal cannot change it:

   ```
   :foreach c in={"\D0\9F\D0\B0";"\CF\E0"} do={ :put ([:convert to=hex $c] . " -> " . [:convert to=hex [:serialize to=json options=json.no-string-conversion {"c"=$c}]]) }
   ```

   ```
   d09fd0b0 -> 7b2263223a22d09fd0b0227d
   cfe0 -> 7b2263223a22cfe0227d
   ```

   Both UTF-8 ("Па") and Windows-1251 ("Па") bytes appear in the JSON unchanged. Nothing is
   escaped as `\u00XX` and nothing is transcoded. JSON is valid UTF-8 only if the source
   bytes were valid UTF-8.

2. Typing Cyrillic in the WinBox terminal:

   ```
   :local c "Тест"; :put [:convert to=hex $c]
   ```

   The output is empty: the WinBox terminal drops Cyrillic input, so comments with Cyrillic
   cannot be set from it.

3. Typing Cyrillic in a WinBox dialog. A disabled test entry was created with
   `/ip firewall address-list add list=enc-test address=192.0.2.1 disabled=yes comment="x"`,
   its Comment field was changed to "Па" in the WinBox dialog, and the bytes were read back:

   ```
   :put [:convert to=hex [/ip firewall address-list get [find list="enc-test"] comment]]
   ```

   ```
   d09fd0b0
   ```

   The WinBox dialog stores UTF-8.

4. Existing lease comments on that router were all plain ASCII.

## Conclusion

- Text entered through current WinBox dialogs is UTF-8 and arrives in Home Assistant
  intact.
- RouterOS forwards whatever bytes are stored. Non-UTF-8 text can only come from legacy
  sources: comments typed in WinBox 3 on a Windows system with a Windows-1251 code page,
  imported `.rsc` files in that encoding, or scripts that write raw bytes.
- With no Windows-1251 fallback, one such comment makes the whole snapshot invalid UTF-8.
  The integration still accepts the snapshot: invalid bytes are replaced with `�` (U+FFFD),
  so presence keeps working and only that comment is shown garbled until it is fixed.
- To find such comments, compare a comment with its hex form (`:convert to=hex`): single
  bytes in the C0–FF range without a D0/D1 lead byte indicate Windows-1251.
