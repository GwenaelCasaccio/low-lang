-- le crible d'Ératosthène dans une table : TNEW, TSETV (ajout à la fin), TGETV, IST
local function sieve(n)
  local p = {}
  for i = 1, n do p[i] = true end
  p[1] = false
  local count = 0
  for i = 2, n do
    if p[i] then
      count = count + 1
      local j = i * i
      while j <= n do
        p[j] = false
        j = j + i
      end
    end
  end
  return count
end

local total = 0
for k = 1, 20 do
  total = total + sieve(1000000)
end
print(total)
