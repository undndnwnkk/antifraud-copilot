local seen = redis.call('GET', KEYS[4])
if seen then
  return seen
end

local payment_id = ARGV[1]
local ts = tonumber(ARGV[2])
local outgoing = ARGV[3] == '1'
local amount = ARGV[4]
local device = ARGV[5]
local night = ARGV[6] == '1'
local burst_size = tonumber(ARGV[7])
local burst_window = tonumber(ARGV[8])
local ttl = tonumber(ARGV[9])

local total = redis.call('HGET', KEYS[1], 'total') or '0'
local count = redis.call('HGET', KEYS[1], 'count') or '0'
local rules = {}

if device ~= '' then
  local known = redis.call('SCARD', KEYS[2])
  if known > 0 and night and redis.call('SISMEMBER', KEYS[2], device) == 0 then
    table.insert(rules, 'new_device_at_night')
  end
  redis.call('SADD', KEYS[2], device)
end

redis.call('ZREMRANGEBYSCORE', KEYS[3], '-inf', ts - burst_window)
redis.call('ZADD', KEYS[3], ts, payment_id)
if redis.call('ZCARD', KEYS[3]) > burst_size then
  table.insert(rules, 'burst')
end

if outgoing then
  redis.call('HINCRBY', KEYS[1], 'total', amount)
  redis.call('HINCRBY', KEYS[1], 'count', 1)
end

local result = total .. '|' .. count .. '|' .. table.concat(rules, ',')
redis.call('SET', KEYS[4], result, 'EX', ttl)
for i = 1, 3 do
  redis.call('EXPIRE', KEYS[i], ttl)
end
return result
