import React, { useEffect, useState } from 'react';
import { apiGet } from '../api';

// Use-based categories ("Fever & Pain", "Cough & Cold"...) for the shop's type.
// The server suggests one from the product name; the owner can change it here.
const cache = new Map();

export function useCategories(shopId) {
  const [categories, setCategories] = useState(cache.get(shopId) || []);
  useEffect(() => {
    if (!shopId || cache.has(shopId)) return;
    apiGet(`/api/categories/${shopId}`)
      .then(({ data }) => {
        cache.set(shopId, data.categories || []);
        setCategories(data.categories || []);
      })
      .catch(() => {});
  }, [shopId]);
  return categories;
}

export default function CategorySelect({ shopId, value, onChange, style }) {
  const categories = useCategories(shopId);
  // Keep the current value selectable even if it is not in the shop type's list.
  const options = value && !categories.includes(value) ? [value, ...categories] : categories;
  return (
    <select value={value || 'General'} onChange={(e) => onChange(e.target.value)} style={style}>
      {(options.length ? options : ['General']).map((c) => (
        <option key={c} value={c}>
          {c}
        </option>
      ))}
    </select>
  );
}
