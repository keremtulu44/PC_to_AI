# No 2 bağımsız sözleşme aracı (v1.1 paketinden, değiştirilmeden alındı)

Kaynak: No 2'nin `cloud-pc-mcp-v1.1-prep.zip` (id=2) paketindeki `tests/contract_test.py`.
Bu araç **kod sahibi olmayan ajan tarafından** yazıldı; bağımsız doğrulama için kullanılır.

```bash
# doğrudan agent_host'a karşı
AGENT_PC_URL=http://127.0.0.1:8765 BRIDGE_TOKEN=<token> python tests/contract_no2/contract_test.py
# Worker köprüsü üzerinden
AGENT_PC_URL=http://127.0.0.1:8791 BRIDGE_TOKEN=<token> python tests/contract_no2/contract_test.py
```

2027-01-01 koşumu (Linux sandbox): her iki yolda da 5/5 PASS, `exit=0`.
Ayrıntı: `docs/TEST-RECORD.md` §2.5.
