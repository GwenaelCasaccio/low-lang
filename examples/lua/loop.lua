-- une boucle numérique sur des doubles : FORI / FORL, MULVV, ADDVN, DIVVN
local s = 0
local x = 1
for i = 1, 100000000 do
  s = s + x * x
  x = x + 0.5
  if x > 1000 then x = x / 1000 end
end
print(s)
