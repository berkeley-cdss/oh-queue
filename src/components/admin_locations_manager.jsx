import { AdminItemsBooleanField } from "./admin_items_boolean_field";
import { AdminItemsManager } from "./admin_items_manager";
import { AdminItemsTextField } from "./admin_items_text_field";

export function AdminLocationsManager({ state }) {
  const { locations } = state;

  return (
    <AdminItemsManager
      itemType="location"
      columns={["ID", "Name", "Zoom Link (optional)", "Online", "Visibility"]}
      items={Object.values(locations).filter(({ name }) => name !== "Online")}
      note="New locations start out hidden, so you can finish setting them up (adding a Zoom link, marking them online) before students can choose them. Switch Visibility to Visible when a location is ready."
    >
      {(item) => [
        item.id,
        <AdminItemsTextField
          itemType="location"
          placeholder="New Name"
          propType="name"
          item={item}
        />,
        <AdminItemsTextField
          itemType="location"
          placeholder="Zoom Link (optional)"
          propType="link"
          item={item}
        />,
        <AdminItemsBooleanField
          itemType="location"
          propType="online"
          label={`${item.name} online`}
          item={item}
        />,
        <AdminItemsBooleanField
          itemType="location"
          propType="visible"
          label={`${item.name} visibility`}
          item={item}
          onText="Visible"
          offText="Hidden"
        />,
      ]}
    </AdminItemsManager>
  );
}
