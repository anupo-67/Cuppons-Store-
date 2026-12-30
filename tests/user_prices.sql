-- Run on a disposable V66 database. All data rolls back.
begin;
set local plpgsql.check_asserts = on;
do $$
declare
  uid bigint := 719901; other bigint := 719902; k text; r jsonb; keyname text := 'Plan.with:spaces & 1M';
begin
  assert not has_function_privilege('anon','set_user_price(bigint,text,numeric,numeric)','EXECUTE');
  assert not has_function_privilege('authenticated','stock_buy_priced(bigint,text,int,numeric,text,text,boolean,text,numeric,numeric)','EXECUTE');
  insert into users(tg_id,balance) values(uid,100),(other,100);
  perform set_user_price(uid,keyname,3.123456,null);
  assert (select product_prices->>keyname from users where tg_id=uid)='3.123456';
  assert (select product_prices from users where tg_id=other)='{}'::jsonb;
  begin
    perform set_user_price(uid,keyname,1,null);
    raise exception 'stale edit accepted';
  exception when raise_exception then
    assert sqlerrm='price_changed';
  end;
  begin
    perform web_reserve_priced(uid,'CH-wrong','wrong',keyname,'Private',2,6,3,2,0);
    raise exception 'stale quote accepted';
  exception when raise_exception then
    assert sqlerrm='price_changed';
  end;
  begin
    perform web_reserve_priced(uid,'CH-floor','floor',keyname,'Private',2,6.246912,3.123456,3,10);
    raise exception 'loss allowed';
  exception when raise_exception then
    assert sqlerrm='price_changed';
  end;
  assert not exists(select 1 from orders where tg_id=uid);
  assert (select balance from users where tg_id=uid)=100;
  r:=web_reserve_priced(uid,'CH-price','special',keyname,'Private',2,6.246912,3.123456,2,10);
  assert (r->>'created')::boolean;
  perform set_user_price(uid,keyname,null,3.123456);
  r:=store_finish_order('CH-price','completed',null,'["a","b"]',4,6.246912,'sup');
  assert (r->'order'->>'charged')::numeric=6.246912;
  assert (r->'order'->>'personal_price')::boolean;
  assert not (web_reserve_priced(uid,'CH-price','special',keyname,'Private',2,6.246912,3.123456,2,10)->>'created')::boolean;
  assert (select balance from users where tg_id=uid)=93.753088;
  begin
    perform web_reserve_priced(uid,'WB-stale','stale',keyname,'Private',1,3.123456,3.123456,2,0);
    raise exception 'reset price accepted';
  exception when raise_exception then
    assert sqlerrm='price_changed';
  end;
  k:=stock_manage('create',null,'{"name":"Private","category":"Test","price":4,"cost":2,"max_qty":5,"low_at":1}','test')->>'key';
  perform stock_manage('import',k,'{"items":["unit1","unit2","unit3","unit4"]}','test');
  perform stock_manage('publish',k,'{}','test');
  perform set_user_price(uid,keyname,2.1,null);
  begin
    perform stock_buy_priced(uid,k,1,4,'CH-low','low',false,keyname,2.1,10);
    raise exception 'private floor bypassed';
  exception when raise_exception then
    assert sqlerrm='price_changed';
  end;
  begin
    perform stock_buy_priced(uid,k,1,4,'AP-private','private',true,keyname,2.1,0);
    raise exception 'reseller visibility bypassed';
  exception when raise_exception then
    assert sqlerrm='stock_changed';
  end;
  perform set_user_price(uid,keyname,2.2,2.1);
  r:=stock_buy_priced(uid,k,2,4,'WB-special','local',false,keyname,2.2,10);
  assert (r->'order'->>'charged')::numeric=4.4;
  assert not (stock_buy_priced(uid,k,2,4,'WB-special','local',false,keyname,2.2,10)->>'changed')::boolean;
  assert (select balance from users where tg_id=uid)=89.353088;
  r:=stock_buy_priced(other,k,1,4,'CH-default','normal',false,k,null,10);
  assert (r->'order'->>'charged')::numeric=4;
  assert (select count(*) from audit_log where action='user_price' and target=uid::text)=4;
end $$;
rollback;
