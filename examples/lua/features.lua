-- le sous-ensemble entier : ce que tests/test_lua.py vérifie, ligne par ligne
local function max(a, b)
  if a > b then return a else return b end
end

local function count_down(n)
  local k = 0
  while true do
    if n <= 0 then break end
    n = n - 1
    k = k + 1
  end
  return k
end

local function nothing()
end

print(1 + 2 * 3)          -- 7
print((1 + 2) * 3)        -- 9
print(10 / 4)             -- 2.5
print(-max(3, 8))         -- -8
print(7 - 10)             -- -3
print(2 - 0.5 * 2)        -- 1
local a = 5
a = a * a - a
print(a)                  -- 20
print(count_down(12))     -- 12
local t = {}
for i = 1, 10 do t[i] = i * i end
print(#t)                 -- 10
print(t[7])               -- 49
print(t[11])              -- nil
t[11] = 0.25
print(#t)                 -- 11
local s = 0
for i = 10, 1, -3 do s = s + i end
print(s)                  -- 22 (10 + 7 + 4 + 1)
if t[3] == 9 then print(true) else print(false) end   -- true
if t[3] ~= 9 then print(1) elseif t[4] == 16 then print(2) else print(3) end  -- 2
print(not t[12])          -- true
print(nothing())          -- nil
local b = 3
b = 1 + b * (2 + b)
print(b)                  -- 16
if 0 then print(0) end    -- 0 (0 est vrai en Lua)
local z = 0 / 0
if z ~= z then print(-1) end   -- -1 (NaN)
