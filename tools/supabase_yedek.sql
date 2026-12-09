-- Etimokart yedekleri için Supabase tablosu. Supabase > SQL Editor'e yapıştırıp bir kez çalıştır.
-- Yedekler 2 gün sonra otomatik silinir (pg_cron ile her saat başı).

create table if not exists public.yedekler (
  id          bigint generated always as identity primary key,
  ad          text        not null,                       -- etimokart-2026-12-01_1000.db
  boyut       bigint      not null default 0,             -- özgün .db dosyasının bayt boyutu
  veri        text        not null,                       -- gzip + base64
  olusturma   timestamptz not null default now()
);

create index if not exists yedekler_olusturma_idx on public.yedekler (olusturma);

-- Güvenlik: RLS açık. Aşağıda yalnızca anon için "ekleme" politikası var; okuma/değiştirme/silme KİMSEYE açık değil
-- (secret/service_role anahtar RLS'i aşar; Supabase paneline kendi hesabınla girince de her şeyi görürsün).
alter table public.yedekler enable row level security;
revoke all on public.yedekler from anon, authenticated;

-- YALNIZCA EKLEME izni (publishable/anon anahtarla yedek EKLENEBİLİR; OKUNAMAZ, DEĞİŞTİRİLEMEZ, SİLİNEMEZ).
-- Sunucu publishable anahtarı kullanıyorsa yedekler bununla yüklenir; eski yedekleri aşağıdaki pg_cron işi siler.
-- (Secret anahtar kullanıyorsan bu bölüm gerekmez ama zararı da yoktur.)
grant insert on public.yedekler to anon;
do $$
declare dizi text := pg_get_serial_sequence('public.yedekler', 'id');
begin
  if dizi is not null then execute format('grant usage on sequence %s to anon', dizi); end if;
end $$;
drop policy if exists "anon yalnizca ekleyebilir" on public.yedekler;
create policy "anon yalnizca ekleyebilir" on public.yedekler
  for insert to anon
  with check (octet_length(veri) <= 40000000);   -- tek satır en çok ~40 MB

-- 2 günden eski yedekleri silen fonksiyon
create or replace function public.eski_yedekleri_sil()
returns void
language sql
as $$
  delete from public.yedekler where olusturma < now() - interval '2 days';
$$;

revoke execute on function public.eski_yedekleri_sil() from public, anon, authenticated;

-- Zamanlama: önce Dashboard > Database > Extensions bölümünden "pg_cron" eklentisini aç.
create extension if not exists pg_cron;

select cron.unschedule('etimokart-eski-yedekleri-sil')
 where exists (select 1 from cron.job where jobname = 'etimokart-eski-yedekleri-sil');

select cron.schedule('etimokart-eski-yedekleri-sil', '0 * * * *', $$select public.eski_yedekleri_sil();$$);

-- Kontrol:
--   select ad, boyut, olusturma from public.yedekler order by olusturma desc;
--   select * from cron.job;
--
-- Yedeği geri almak (örnek, bilgisayarda): Supabase paneline kendi hesabınla girerek Table Editor'den okursun
-- (anon/publishable anahtarla OKUNAMAZ — bilerek):
--   1) Tablo editöründen ilgili satırın "veri" sütununu bir dosyaya kaydet (veri.txt)
--   2) base64 -d veri.txt | gunzip > etimokart.db
