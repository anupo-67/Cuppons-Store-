-- V66. Per-account unit prices, keyed by the public catalog key.
begin;
alter table public.users add column if not exists product_prices jsonb not null default '{}';
alter table public.orders add column if not exists personal_price boolean not null default false;

-- Lock the same wallet as checkout. Keep concurrent edits to different products.
create or replace function public.set_user_price(p_uid bigint, p_key text, p_price numeric, p_previous numeric)
returns void language plpgsql security invoker set search_path=public as $$
declare prior numeric;
begin
  if nullif(btrim(p_key),'') is null or (p_price is not null and
      (p_price<=0 or p_price>=100000000 or p_price<>round(p_price,6))) then
    raise exception 'invalid_price';
  end if;
  select (product_prices->>p_key)::numeric into strict prior from users where tg_id=p_uid for update;
  if prior is distinct from p_previous then raise exception 'price_changed'; end if;
  update users set product_prices=case when p_price is null then product_prices-p_key
    else jsonb_set(product_prices,array[p_key],to_jsonb(p_price::text)) end where tg_id=p_uid;
  insert into audit_log(actor,action,target,detail) values('web','user_price',p_uid::text,
    p_key || ' · ' || coalesce(prior::text,'default') || ' → ' || coalesce(p_price::text,'default'));
end $$;

-- Revalidate the exact rule inside the reservation, including a concurrent reset.
create or replace function public.web_reserve_priced(
  p_uid bigint, p_id text, p_idem text, p_key text, p_name text, p_qty int, p_held numeric,
  p_personal numeric, p_cost numeric, p_margin numeric
) returns jsonb language plpgsql security invoker set search_path=public as $$
declare result jsonb; unit numeric;
begin
  result:=web_reserve_order(p_uid,p_id,p_idem,p_key,p_name,p_qty,p_held);
  if not (result->>'created')::boolean then return result; end if;
  select (product_prices->>p_key)::numeric into strict unit from users where tg_id=p_uid;
  if unit is distinct from p_personal then raise exception 'price_changed'; end if;
  if unit is not null then
    if p_held<>unit*p_qty or p_cost is null or p_cost<=0 or
        unit<p_cost*(1+greatest(0,p_margin)/100) then raise exception 'price_changed'; end if;
    update orders set personal_price=true where order_id=p_id;
    result:=jsonb_set(result,'{order,personal_price}','true');
  end if;
  return result;
end $$;

create or replace function public.store_finish_order(
  p_id text, p_status text, p_error text default null, p_items jsonb default null,
  p_cost numeric default null, p_charge numeric default null, p_supplier text default null
) returns jsonb language plpgsql security invoker set search_path = public as $$
declare o orders%rowtype; nb numeric; discount numeric:=0;
begin
  select * into strict o from orders where order_id=p_id and left(order_id,2) in ('AP','CH') for update;
  if o.status <> 'pending' then
    return jsonb_build_object('changed',false,'order',to_jsonb(o));
  end if;
  if p_status='completed' then
    if p_charge is null or p_charge<0 or p_charge>o.held or p_cost is null or p_cost<0
        or jsonb_typeof(p_items) is distinct from 'array' or jsonb_array_length(p_items)<>o.quantity then raise exception 'invalid_settlement'; end if;
    if o.personal_price and (p_charge<>o.held or p_charge<p_cost) then raise exception 'price_changed'; end if;
    if not o.personal_price and left(p_id,2) in ('CH','WB') then
      discount := use_invite_credit(o.tg_id,p_charge,p_cost,o.product_key);
    end if;
    p_charge := p_charge-discount;
    nb := adjust_balance(o.tg_id,o.held-p_charge,p_charge);
    update orders set status=p_status,items=p_items,cost_usdt=p_cost,charged=p_charge,bonus_used=discount,
      api_order_id=p_supplier,completed_at=now() where id=o.id returning * into o;
  elsif p_status in ('failed','review') then
    if p_status='failed' then nb := adjust_balance(o.tg_id,o.held,0); end if;
    update orders set status=p_status,error=p_error where id=o.id returning * into o;
  else raise exception 'invalid_status';
  end if;
  return jsonb_build_object('changed',true,'order',to_jsonb(o),'balance',nb);
end $$;

create or replace function public.web_finish_order(
  p_id text, p_status text, p_error text default null, p_items jsonb default null,
  p_cost numeric default null, p_charge numeric default null, p_supplier text default null
) returns jsonb language plpgsql security invoker set search_path = public as $$
declare o orders%rowtype; nb numeric; discount numeric:=0;
begin
  select * into strict o from orders where order_id=p_id and order_id like 'WB%' for update;
  if o.status <> 'pending' then
    return jsonb_build_object('changed',false,'order',to_jsonb(o));
  end if;
  if p_status='completed' then
    if p_charge is null or p_charge<0 or p_charge>o.held or p_cost is null or p_cost<0
        or jsonb_typeof(p_items) is distinct from 'array' then raise exception 'invalid_settlement'; end if;
    if o.personal_price and (p_charge<>o.held or p_charge<p_cost) then raise exception 'price_changed'; end if;
    if not o.personal_price and left(p_id,2) in ('CH','WB') then
      discount := use_invite_credit(o.tg_id,p_charge,p_cost,o.product_key);
    end if;
    p_charge := p_charge-discount;
    nb := adjust_balance(o.tg_id,o.held-p_charge,p_charge);
    update orders set status=p_status,items=p_items,cost_usdt=p_cost,charged=p_charge,bonus_used=discount,
      api_order_id=p_supplier,completed_at=now() where id=o.id returning * into o;
  elsif p_status in ('failed','review') then
    if p_status='failed' then nb := adjust_balance(o.tg_id,o.held,0); end if;
    update orders set status=p_status,error=p_error where id=o.id returning * into o;
  else raise exception 'invalid_status';
  end if;
  return jsonb_build_object('changed',true,'order',to_jsonb(o),'balance',nb);
end $$;

create or replace function public.stock_buy_priced(p_uid bigint,p_key text,p_qty integer,p_price numeric,
  p_id text,p_idem text,p_api boolean,p_listing text,p_personal numeric,p_margin numeric)
returns jsonb language plpgsql security invoker set search_path=store_inventory,pg_catalog as $$
declare p products%rowtype; o public.orders%rowtype; ids bigint[]; goods jsonb; nb numeric; discount numeric:=0; due numeric; unit numeric;
begin
  perform public.web_lock_wallet(p_uid);
  select * into o from public.orders where idem_key=p_idem;
  if found then
    if o.tg_id<>p_uid or o.product_key<>p_key or o.quantity<>p_qty then raise exception 'ref_conflict'; end if;
    return jsonb_build_object('changed',false,'order',to_jsonb(o));
  end if;
  select * into p from products where key=p_key for update;
  if not found or not p.active or (coalesce(p_api,true) and not p.reseller) or p_qty is null
      or p_qty not between 1 and least(p.max_qty,p.available) then raise exception 'stock_changed'; end if;
  if p.price is distinct from p_price then raise exception 'price_changed'; end if;
  select (product_prices->>p_listing)::numeric into strict unit from public.users where tg_id=p_uid;
  if unit is distinct from p_personal or unit<p.cost*(1+greatest(0,p_margin)/100) then
    raise exception 'price_changed';
  end if;
  select array_agg(id order by id),jsonb_agg(body order by id) into ids,goods from (
    select id,body from units where key=p_key and body is not null order by id limit p_qty for update
  ) chosen;
  if cardinality(ids) is distinct from p_qty then raise exception 'stock_changed'; end if;
  due:=coalesce(unit,p.price)*p_qty;
  if not p_api and unit is null then
    discount:=public.use_invite_credit(p_uid,due,p.cost*p_qty,p_key);
  end if;
  nb:=public.adjust_balance(p_uid,discount-due,due-discount);
  insert into public.orders(order_id,tg_id,product_key,product_name,quantity,held,cost_usdt,
    charged,bonus_used,idem_key,status,items,completed_at,personal_price)
  values(p_id,p_uid,p_key,p.name,p_qty,due,p.cost*p_qty,due-discount,discount,p_idem,'completed',goods,now(),unit is not null)
  returning * into o;
  update units set body=null,order_id=p_id where id=any(ids);
  update products set available=available-p_qty,sold=sold+p_qty where key=p_key;
  return jsonb_build_object('changed',true,'order',to_jsonb(o),'balance',nb);
end $$;
revoke all on function public.set_user_price(bigint,text,numeric,numeric),
  public.web_reserve_priced(bigint,text,text,text,text,int,numeric,numeric,numeric,numeric),
  public.stock_buy_priced(bigint,text,int,numeric,text,text,boolean,text,numeric,numeric)
  from public,anon,authenticated;
grant execute on function public.set_user_price(bigint,text,numeric,numeric),
  public.web_reserve_priced(bigint,text,text,text,text,int,numeric,numeric,numeric,numeric),
  public.stock_buy_priced(bigint,text,int,numeric,text,text,boolean,text,numeric,numeric)
  to service_role;
notify pgrst, 'reload schema';
commit;
