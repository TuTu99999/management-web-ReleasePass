import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { extendedApi } from '@/api/endpoints/phase-six'
import { CopyField, EpochTime, QueryView, ReadPage, StatusBadge } from '@/components/ReadUI'
import { features } from '@/config/features'
import type { Profile } from '@/types/extended'
import { Unavailable } from './Unavailable'

export function ProfilePage({ cardOwner = true }: { cardOwner?: boolean }) {
  return features.profileV3 ? <ProfileContent cardOwner={cardOwner} /> : <Unavailable title={cardOwner ? 'Hồ sơ người duyệt' : 'Hồ sơ cá nhân'} />
}

function ProfileContent({ cardOwner }: { cardOwner: boolean }) {
  const query = useQuery({ queryKey: ['my-profile'], queryFn: ({ signal }) => extendedApi.profile(signal) })
  return <ReadPage title={cardOwner ? 'Hồ sơ người duyệt' : 'Hồ sơ cá nhân'}>
    <QueryView query={query}>{(profile) => <ProfileDetails profile={profile} cardOwner={cardOwner} />}</QueryView>
  </ReadPage>
}

function ProfileDetails({ profile, cardOwner }: { profile: Profile; cardOwner: boolean }) {
  const photo = useQuery({ queryKey: ['my-profile-photo', profile.photo_sha256], enabled: !!profile.photo_sha256,
    gcTime: 0, queryFn: ({ signal }) => extendedApi.photo(signal) })
  const [url, setUrl] = useState('')
  useEffect(() => {
    if (!photo.data) return
    const objectUrl = URL.createObjectURL(photo.data)
    setUrl(objectUrl)
    return () => URL.revokeObjectURL(objectUrl)
  }, [photo.data])
  const fields = [
    ['Mã nhân viên', profile.employee_code], ['Họ tên', profile.display_name], ['Đơn vị', profile.department],
    ['Chức vụ', profile.job_title], ['Email', profile.email],
  ]
  return <section className="panel space-y-5">
    <h2 className="section-title">Bản đã đồng bộ</h2>
    {profile.photo_sha256 && <QueryView query={photo}>{() => url
      && <img src={url} width={96} height={96} className="size-24 rounded-xl border border-border object-cover" alt="Ảnh hồ sơ đã đồng bộ" />}</QueryView>}
    <dl className="grid gap-4 sm:grid-cols-2">
      {fields.map(([label, value]) => <div key={label}><dt className="text-sm text-muted-foreground">{label}</dt><dd>{value ?? '—'}</dd></div>)}
      {cardOwner && <div><dt className="text-sm text-muted-foreground">Card ID</dt><dd className="break-all">{profile.card_id ? <><code>{profile.card_id}</code><CopyField value={profile.card_id} label="Card ID" /></> : '—'}</dd></div>}
      <div><dt className="text-sm text-muted-foreground">Phiên bản hồ sơ</dt><dd>{profile.profile_version}</dd></div>
      <div><dt className="text-sm text-muted-foreground">Đồng bộ lúc</dt><dd><EpochTime seconds={profile.synced_at} /></dd></div>
      {cardOwner && <div><dt className="text-sm text-muted-foreground">Trạng thái thẻ</dt><dd>{profile.card_status ? <StatusBadge status={profile.card_status} /> : '—'}</dd></div>}
    </dl>
    {cardOwner && <p className="text-sm text-muted-foreground">Mở ReleasePass trên app bằng tài khoản này để xem và cập nhật bản lưu trực tiếp trên thẻ.</p>}
  </section>
}
