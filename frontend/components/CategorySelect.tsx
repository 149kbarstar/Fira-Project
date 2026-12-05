import type { Category } from "@/lib/api";

export default function CategorySelect({
  cats, value, onChange, flag, allowEmpty = true,
}: {
  cats: Category[];
  value: number | "";
  onChange: (v: number | "") => void;
  flag?: string;
  allowEmpty?: boolean;
}) {
  const parents = cats.filter((c) => c.parent_id === null && c.active);
  const fits = (c: Category) => !flag || flag === "ANY" || c.direction === "ANY" || c.direction === flag;
  return (
    <select value={value} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : "")}>
      {allowEmpty && <option value="">— pilih kategori —</option>}
      {parents.map((p) => {
        const kids = cats.filter((c) => c.parent_id === p.id && c.active && fits(c));
        if (kids.length === 0) return fits(p) ? <option key={p.id} value={p.id}>{p.name}</option> : null;
        return (
          <optgroup key={p.id} label={p.name}>
            {kids.map((k) => <option key={k.id} value={k.id}>{k.name}</option>)}
          </optgroup>
        );
      })}
    </select>
  );
}
