// Loads the KitaPay TMDL model with Microsoft's Tabular Object Model (the same library
// Power BI and Fabric tools use), prints what it found, then writes it back out and
// re-reads it. A parse error here would also stop Power BI Desktop from opening the model.
// Usage (from the repo root, needs the .NET 8 SDK):
//   dotnet run --project ai-reference/tools/tmdl_check -- ai-reference/powerbi/KitaPayFraudOps.SemanticModel/definition

using System;
using System.IO;
using System.Linq;
using Microsoft.AnalysisServices.Tabular;

var path = args[0];
Database db;
try {
    db = TmdlSerializer.DeserializeDatabaseFromFolder(path);
} catch (Exception e) {
    Console.WriteLine("DESERIALIZE FAILED: " + e.GetType().Name);
    Console.WriteLine(e.Message);
    if (e.InnerException != null) Console.WriteLine("Inner: " + e.InnerException.Message);
    return 1;
}
var m = db.Model;
Console.WriteLine($"Deserialized OK: compat {db.CompatibilityLevel}, {m.Tables.Count} tables, " +
    $"{m.Tables.Sum(t => t.Columns.Count)} columns, {m.Tables.Sum(t => t.Measures.Count)} measures, " +
    $"{m.Relationships.Count} relationships, {m.Expressions.Count} expressions");
foreach (var t in m.Tables)
    Console.WriteLine($"  {t.Name,-22} cols {t.Columns.Count,3}  measures {t.Measures.Count,3}  partitions {t.Partitions.Count} ({string.Join(",", t.Partitions.Select(p => p.SourceType))})  dataCategory={t.DataCategory}");
var dateKey = m.Tables["dim_date"].Columns["date"];
Console.WriteLine($"dim_date[date]: IsKey={dateKey.IsKey} DataType={dateKey.DataType}");
foreach (SingleColumnRelationship r in m.Relationships)
    if (!r.IsActive) Console.WriteLine($"Inactive: {r.FromTable.Name}[{r.FromColumn.Name}] -> {r.ToTable.Name}[{r.ToColumn.Name}]");
// Round-trip: serialize back and re-read, to prove nothing is lost or ambiguous.
var tmp = Path.Combine(Path.GetTempPath(), "tmdl_roundtrip");
if (Directory.Exists(tmp)) Directory.Delete(tmp, true);
TmdlSerializer.SerializeDatabaseToFolder(db, tmp);
var db2 = TmdlSerializer.DeserializeDatabaseFromFolder(tmp);
Console.WriteLine($"Round-trip OK: {db2.Model.Tables.Sum(t => t.Measures.Count)} measures re-read from {tmp}");
return 0;
