# Test fixtures

| File | Coverage |
| ---- | -------- |
| `smali/HandWritten.smali` | named `.local`/`.param` registers, labels, field/method references |
| `smali/a8.smali` | Minimal abstract class, no methods (edge case) |
| `smali/tz1.smali` | `if-nez`, `:cond_0` label, cross-file `invoke-static` -> `Lvn0;->a()V` |
| `smali/vn0.smali` | Definition target of `tz1`'s invoke; `new-instance`, `invoke-direct`, `throw` |
| `smali/fk1.smali` | try/catch (`:try_start_0` / `:try_end_0` / `:catch_0`), `.catch` directive, `invoke-interface` |
| `smali/Enum.smali` | enum class, enum fields, annotation array values, `<clinit>` |
| `smali/Annotated.smali` | annotations, `.implements`, instance field, constructor, `iget`/`iput-object`, cross-class `invoke-virtual` |
