-- V68. Apply after V67. NULL restores the previous product rules, 0 means sell at cost.
begin;
do $$
begin
  if to_regprocedure('public.user_price_unit(text,numeric)') is null then
    raise exception 'Install upgrade_v67.sql before V68';
  end if;
end $$;
alter table public.users add column if not exists catalog_markup numeric(14,6)
  check (catalog_markup >= 0 and catalog_markup < 100000000);

create or replace function public.set_user_catalog_markup(
  p_uid bigint, p_markup numeric, p_previous numeric
) returns void language plpgsql security invoker set search_path=public as $$
declare prior numeric;
begin
  if p_markup is not null and (p_markup<0 or p_markup>=100000000 or p_markup<>round(p_markup,6)) then
    raise exception 'invalid_price';
  end if;
  select catalog_markup into strict prior from users where tg_id=p_uid for update;
  if prior is distinct from p_previous then raise exception 'price_changed'; end if;
  update users set catalog_markup=p_markup where tg_id=p_uid;
  insert into audit_log(actor,action,target,detail) values('web','user_catalog_markup',p_uid::text,
    coalesce(prior::text||'%','off') || ' → ' || coalesce(p_markup::text||'%','off'));
end $$;

-- Resolve the effective rule again under the same wallet lock that protects payment.
create or replace function public.web_reserve_priced(
  p_uid bigint, p_id text, p_idem text, p_key text, p_name text, p_qty int, p_held numeric,
  p_personal numeric, p_cost numeric, p_margin numeric
) returns jsonb language plpgsql security invoker set search_path=public as $$
declare result jsonb; unit numeric;
begin
  result:=web_reserve_order(p_uid,p_id,p_idem,p_key,p_name,p_qty,p_held);
  if not (result->>'created')::boolean then return result; end if;
  select user_price_unit(coalesce('markup:'||catalog_markup,product_prices->>p_key),p_cost) into strict unit from users where tg_id=p_uid;
  if unit is distinct from p_personal then raise exception 'price_changed'; end if;
  if unit is not null then
    if p_held<>unit*p_qty or p_cost is null or p_cost<=0 or
        unit<p_cost*(1+greatest(0,p_margin)/100) then raise exception 'price_changed'; end if;
    update orders set personal_price=true where order_id=p_id;
    result:=jsonb_set(result,'{order,personal_price}','true');
  end if;
  return result;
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
  select public.user_price_unit(coalesce('markup:'||catalog_markup,product_prices->>p_listing),p.cost) into strict unit from public.users where tg_id=p_uid;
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
revoke all on function public.set_user_catalog_markup(bigint,numeric,numeric)
  from public,anon,authenticated;
grant execute on function public.set_user_catalog_markup(bigint,numeric,numeric) to service_role;
notify pgrst, 'reload schema';
commit;
